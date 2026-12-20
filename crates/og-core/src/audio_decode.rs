//! Pure-Rust Wwise `.wem` (Vorbis / PCM / IEEE Float / IMA ADPCM / Extensible) to PCM16 `.wav` decoder.

use std::fs;
use std::io::Cursor;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use rayon::prelude::*;
use symphonia::core::audio::sample::Sample;
use symphonia::core::codecs::audio::AudioDecoderOptions;
use symphonia::core::errors::Error as SymphError;
use symphonia::core::formats::probe::Hint;
use symphonia::core::formats::{FormatOptions, TrackType};
use symphonia::core::io::MediaSourceStream;
use symphonia::core::meta::MetadataOptions;
use ww2ogg::{CodebookLibrary, WwiseRiffVorbis};

use crate::{OzError, Result};

const IMA_INDEX_TABLE: [i32; 16] = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8];
const IMA_STEP_TABLE: [i32; 89] = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
    494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
    2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493,
    10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
];

/// Decoded interleaved 16-bit signed PCM audio buffer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WavPcm {
    pub sample_rate: u32,
    pub channels: u16,
    pub samples: Vec<i16>,
}

/// Summary statistics for parallel `.wem` -> `.wav` batch conversion.
#[derive(Debug, Default, Clone, Copy, PartialEq)]
pub struct DecodeBatchStats {
    pub decoded: usize,
    pub failed: usize,
    pub elapsed_ms: f64,
}

struct RiffChunks<'a> {
    big_endian: bool,
    fmt_tag: u16,
    channels: u16,
    sample_rate: u32,
    block_align: u16,
    bits_per_sample: u16,
    fmt: &'a [u8],
    data: &'a [u8],
}

fn read_u16_end(data: &[u8], off: usize, big_endian: bool) -> Option<u16> {
    let s: [u8; 2] = data.get(off..off + 2)?.try_into().ok()?;
    Some(if big_endian {
        u16::from_be_bytes(s)
    } else {
        u16::from_le_bytes(s)
    })
}

fn read_u32_end(data: &[u8], off: usize, big_endian: bool) -> Option<u32> {
    let s: [u8; 4] = data.get(off..off + 4)?.try_into().ok()?;
    Some(if big_endian {
        u32::from_be_bytes(s)
    } else {
        u32::from_le_bytes(s)
    })
}

fn parse_riff_chunks(data: &[u8]) -> Option<RiffChunks<'_>> {
    if data.len() < 20 {
        return None;
    }
    let big_endian = match &data[..4] {
        b"RIFF" => false,
        b"RIFX" => true,
        _ => return None,
    };
    let mut fmt_slice: Option<&[u8]> = None;
    let mut data_slice: Option<&[u8]> = None;
    let mut pos = 12usize;
    while pos + 8 <= data.len() {
        let cid = &data[pos..pos + 4];
        let csz = read_u32_end(data, pos + 4, big_endian)? as usize;
        let payload_start = pos + 8;
        let payload_end = payload_start.checked_add(csz)?;
        let clamped_end = payload_end.min(data.len());
        if cid == b"fmt " {
            fmt_slice = Some(&data[payload_start..clamped_end]);
        } else if cid == b"data" {
            data_slice = Some(&data[payload_start..clamped_end]);
        }
        let step = 8usize.checked_add(csz)?.checked_add(csz & 1)?;
        pos = pos.checked_add(step)?;
    }
    let fmt = fmt_slice?;
    if fmt.len() < 16 {
        return None;
    }
    Some(RiffChunks {
        big_endian,
        fmt_tag: read_u16_end(fmt, 0, big_endian)?,
        channels: read_u16_end(fmt, 2, big_endian)?,
        sample_rate: read_u32_end(fmt, 4, big_endian)?,
        block_align: read_u16_end(fmt, 12, big_endian)?,
        bits_per_sample: read_u16_end(fmt, 14, big_endian)?,
        fmt,
        data: data_slice.unwrap_or(&[]),
    })
}

#[cfg(test)]
fn find_riff_fmt_tag(data: &[u8]) -> Option<u16> {
    parse_riff_chunks(data).map(|c| c.fmt_tag)
}

#[inline]
fn decode_ima_nibble(nibble: u8, predictor: &mut i32, step_index: &mut i32) -> i16 {
    let step = IMA_STEP_TABLE[(*step_index).clamp(0, 88) as usize];
    let mut diff = step >> 3;
    if (nibble & 4) != 0 {
        diff += step;
    }
    if (nibble & 2) != 0 {
        diff += step >> 1;
    }
    if (nibble & 1) != 0 {
        diff += step >> 2;
    }
    if (nibble & 8) != 0 {
        *predictor -= diff;
    } else {
        *predictor += diff;
    }
    *predictor = (*predictor).clamp(-32768, 32767);
    *step_index = (*step_index + IMA_INDEX_TABLE[(nibble & 0x0F) as usize]).clamp(0, 88);
    *predictor as i16
}

fn decode_wwise_ima_adpcm(chunks: &RiffChunks<'_>) -> Result<WavPcm> {
    let ch = usize::from(chunks.channels);
    if ch == 0 || chunks.sample_rate == 0 {
        return Err(OzError::InvalidFormat(
            "Invalid Wwise IMA ADPCM header (0 channels or sample rate)".into(),
        ));
    }
    let block_align = usize::from(chunks.block_align);
    if block_align == 0 || block_align % ch != 0 {
        return Err(OzError::InvalidFormat(format!(
            "Unsupported Wwise IMA ADPCM block_align={block_align} for {ch} channel(s)"
        )));
    }
    let per_ch = block_align / ch;
    if per_ch < 4 {
        return Err(OzError::InvalidFormat(format!(
            "Wwise IMA ADPCM per-channel block too small ({per_ch} bytes)"
        )));
    }
    if chunks.data.len() < block_align {
        return Err(OzError::InvalidFormat(
            "Wwise IMA ADPCM data chunk truncated".into(),
        ));
    }

    let data_bytes_per_ch = per_ch - 4;
    let samples_per_ch_blk = 1 + data_bytes_per_ch * 2;
    let block_count = chunks.data.len() / block_align;
    let mut out = Vec::with_capacity(block_count * samples_per_ch_blk * ch);
    let mut ch_bufs: Vec<Vec<i16>> = vec![vec![0i16; samples_per_ch_blk]; ch];

    for blk_idx in 0..block_count {
        let blk = &chunks.data[blk_idx * block_align..(blk_idx + 1) * block_align];
        for (c, buf) in ch_bufs.iter_mut().enumerate() {
            let cb = &blk[c * per_ch..(c + 1) * per_ch];
            let raw_pred = if chunks.big_endian {
                i16::from_be_bytes([cb[0], cb[1]])
            } else {
                i16::from_le_bytes([cb[0], cb[1]])
            };
            let mut pred = i32::from(raw_pred);
            let mut step_idx = i32::from(cb[2]).clamp(0, 88);
            buf[0] = raw_pred;
            let mut s_idx = 1usize;
            for &byte in &cb[4..] {
                buf[s_idx] = decode_ima_nibble(byte & 0x0F, &mut pred, &mut step_idx);
                s_idx += 1;
                buf[s_idx] = decode_ima_nibble((byte >> 4) & 0x0F, &mut pred, &mut step_idx);
                s_idx += 1;
            }
        }
        for s_idx in 0..samples_per_ch_blk {
            for buf in &ch_bufs {
                out.push(buf[s_idx]);
            }
        }
    }

    Ok(WavPcm {
        sample_rate: chunks.sample_rate,
        channels: chunks.channels,
        samples: out,
    })
}

fn decode_direct_pcm_or_float(chunks: &RiffChunks<'_>, is_float: bool) -> Result<WavPcm> {
    let ch = chunks.channels;
    if ch == 0 || chunks.sample_rate == 0 || chunks.data.is_empty() {
        return Err(OzError::InvalidFormat(
            "Invalid PCM/Float WAV chunk header or empty data".into(),
        ));
    }
    let bps = chunks.bits_per_sample;
    let be = chunks.big_endian;
    let mut samples = Vec::new();
    if is_float {
        if bps == 32 {
            samples.reserve(chunks.data.len() / 4);
            for f in chunks.data.chunks_exact(4) {
                let b: [u8; 4] = f.try_into().unwrap();
                let v = if be {
                    f32::from_be_bytes(b)
                } else {
                    f32::from_le_bytes(b)
                };
                samples.push((v.clamp(-1.0, 1.0) * 32767.0) as i16);
            }
        } else if bps == 64 {
            samples.reserve(chunks.data.len() / 8);
            for f in chunks.data.chunks_exact(8) {
                let b: [u8; 8] = f.try_into().unwrap();
                let v = if be {
                    f64::from_be_bytes(b)
                } else {
                    f64::from_le_bytes(b)
                };
                samples.push((v.clamp(-1.0, 1.0) * 32767.0) as i16);
            }
        } else {
            return Err(OzError::InvalidFormat(format!(
                "Unsupported IEEE Float bit depth: {bps}"
            )));
        }
    } else {
        match bps {
            8 => {
                samples.reserve(chunks.data.len());
                for &u in chunks.data {
                    samples.push((i16::from(u) - 128) << 8);
                }
            }
            16 => {
                samples.reserve(chunks.data.len() / 2);
                for s in chunks.data.chunks_exact(2) {
                    let v = if be {
                        i16::from_be_bytes([s[0], s[1]])
                    } else {
                        i16::from_le_bytes([s[0], s[1]])
                    };
                    samples.push(v);
                }
            }
            24 => {
                samples.reserve(chunks.data.len() / 3);
                for s in chunks.data.chunks_exact(3) {
                    let raw = if be {
                        ((i32::from(s[0] as i8)) << 16) | (i32::from(s[1]) << 8) | i32::from(s[2])
                    } else {
                        ((i32::from(s[2] as i8)) << 16) | (i32::from(s[1]) << 8) | i32::from(s[0])
                    };
                    samples.push((raw >> 8).clamp(-32768, 32767) as i16);
                }
            }
            32 => {
                samples.reserve(chunks.data.len() / 4);
                for s in chunks.data.chunks_exact(4) {
                    let b: [u8; 4] = s.try_into().unwrap();
                    let raw = if be {
                        i32::from_be_bytes(b)
                    } else {
                        i32::from_le_bytes(b)
                    };
                    samples.push((raw >> 16).clamp(-32768, 32767) as i16);
                }
            }
            _ => {
                return Err(OzError::InvalidFormat(format!(
                    "Unsupported PCM bit depth: {bps}"
                )));
            }
        }
    }

    if samples.is_empty() {
        return Err(OzError::InvalidFormat(
            "PCM/Float audio chunk contained 0 decodable samples".into(),
        ));
    }
    Ok(WavPcm {
        sample_rate: chunks.sample_rate,
        channels: ch,
        samples,
    })
}

fn wem_vorbis_to_ogg(wem_bytes: &[u8], use_aotuv: bool, inline_full: bool) -> Result<Vec<u8>> {
    let cursor = Cursor::new(wem_bytes);
    let mut converter = if inline_full {
        let cb = CodebookLibrary::empty();
        WwiseRiffVorbis::builder(cursor, cb)
            .inline_codebooks(true)
            .full_setup(true)
            .build()
    } else {
        let cb = if use_aotuv {
            CodebookLibrary::aotuv_codebooks()
        } else {
            CodebookLibrary::default_codebooks()
        }
        .map_err(|e| OzError::InvalidFormat(format!("Codebook load failed: {e}")))?;
        WwiseRiffVorbis::new(cursor, cb)
    }
    .map_err(|e| OzError::InvalidFormat(format!("Wwise Vorbis header parse failed: {e}")))?;

    let mut ogg_buf = Vec::with_capacity(wem_bytes.len().saturating_add(4096));
    converter
        .generate_ogg(&mut ogg_buf)
        .map_err(|e| OzError::InvalidFormat(format!("ww2ogg packet rewrite failed: {e}")))?;
    Ok(ogg_buf)
}

fn decode_container_bytes_symphonia(bytes: Vec<u8>, ext_hint: &str) -> Result<WavPcm> {
    let mss = MediaSourceStream::new(Box::new(Cursor::new(bytes)), Default::default());
    let mut hint = Hint::new();
    if !ext_hint.is_empty() {
        hint.with_extension(ext_hint);
    }

    let mut format = symphonia::default::get_probe()
        .probe(
            &hint,
            mss,
            FormatOptions::default(),
            MetadataOptions::default(),
        )
        .map_err(|e| OzError::InvalidFormat(format!("Audio probe ({ext_hint}) failed: {e}")))?;

    let track = format
        .default_track(TrackType::Audio)
        .ok_or_else(|| OzError::InvalidFormat("No audio track found in stream".into()))?;
    let track_id = track.id;
    let audio_params = track
        .codec_params
        .as_ref()
        .and_then(|cp| cp.audio())
        .ok_or_else(|| OzError::InvalidFormat("Missing audio codec parameters".into()))?;

    let mut sample_rate = audio_params.sample_rate.unwrap_or(0);
    let mut channels = audio_params
        .channels
        .as_ref()
        .map(|c| c.count() as u16)
        .unwrap_or(0);

    let mut decoder = symphonia::default::get_codecs()
        .make_audio_decoder(audio_params, &AudioDecoderOptions::default())
        .map_err(|e| OzError::InvalidFormat(format!("Unsupported audio codec: {e}")))?;

    let mut out_samples: Vec<i16> = Vec::new();
    let mut frame_buf: Vec<i16> = Vec::new();

    loop {
        let packet = match format.next_packet() {
            Ok(Some(pkt)) => pkt,
            Ok(None) => break,
            Err(SymphError::ResetRequired) => break,
            Err(SymphError::IoError(err)) if err.kind() == std::io::ErrorKind::UnexpectedEof => {
                break
            }
            Err(err) => {
                if !out_samples.is_empty() {
                    break;
                }
                return Err(OzError::InvalidFormat(format!("Audio demux error: {err}")));
            }
        };
        if packet.track_id != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(audio_buf) => {
                if sample_rate == 0 {
                    sample_rate = audio_buf.spec().rate();
                }
                if channels == 0 {
                    channels = audio_buf.spec().channels().count() as u16;
                }
                let needed = audio_buf.samples_interleaved();
                if needed > 0 {
                    frame_buf.resize(needed, i16::MID);
                    audio_buf.copy_to_slice_interleaved(&mut frame_buf);
                    out_samples.extend_from_slice(&frame_buf);
                }
            }
            Err(SymphError::DecodeError(_)) | Err(SymphError::IoError(_)) => continue,
            Err(err) => {
                return Err(OzError::InvalidFormat(format!("Audio decode error: {err}")));
            }
        }
    }

    if out_samples.is_empty() || sample_rate == 0 || channels == 0 {
        return Err(OzError::InvalidFormat(
            "Decoded audio stream produced 0 PCM samples".into(),
        ));
    }

    Ok(WavPcm {
        sample_rate,
        channels,
        samples: out_samples,
    })
}

fn decode_wem_vorbis(wem_bytes: &[u8]) -> Result<WavPcm> {
    let mut last_err = OzError::InvalidFormat("WEM Vorbis decode failed".into());
    for (use_aotuv, inline_full) in [(true, false), (false, false), (false, true)] {
        match wem_vorbis_to_ogg(wem_bytes, use_aotuv, inline_full)
            .and_then(|ogg| decode_container_bytes_symphonia(ogg, "ogg"))
        {
            Ok(pcm) => return Ok(pcm),
            Err(e) => last_err = e,
        }
    }
    Err(last_err)
}

/// Decode a Wwise `.wem` payload (Vorbis `0xFFFF`, Wwise IMA ADPCM `0x0002`/`0x8311`,
/// `WAVE_FORMAT_EXTENSIBLE` `0xFFFE`, PCM `0x0001`, IEEE Float `0x0003`) into PCM16.
pub fn decode_wem_to_pcm(wem_bytes: &[u8]) -> Result<WavPcm> {
    let chunks = parse_riff_chunks(wem_bytes)
        .ok_or_else(|| OzError::InvalidFormat("Input is not a valid RIFF/RIFX .wem".into()))?;

    match chunks.fmt_tag {
        0xFFFF => decode_wem_vorbis(wem_bytes),
        0x0002 | 0x8311 => decode_wwise_ima_adpcm(&chunks)
            .or_else(|_| decode_container_bytes_symphonia(wem_bytes.to_vec(), "wav")),
        0xFFFE => {
            if chunks.fmt.len() >= 26 {
                let sub_tag = read_u16_end(chunks.fmt, 24, chunks.big_endian).unwrap_or(0);
                match sub_tag {
                    0x0001 => return decode_direct_pcm_or_float(&chunks, false),
                    0x0003 => return decode_direct_pcm_or_float(&chunks, true),
                    0xFFFF => return decode_wem_vorbis(wem_bytes),
                    _ => {}
                }
            }
            decode_container_bytes_symphonia(wem_bytes.to_vec(), "wav")
        }
        0x0001 => decode_container_bytes_symphonia(wem_bytes.to_vec(), "wav")
            .or_else(|_| decode_direct_pcm_or_float(&chunks, false)),
        0x0003 => decode_container_bytes_symphonia(wem_bytes.to_vec(), "wav")
            .or_else(|_| decode_direct_pcm_or_float(&chunks, true)),
        0x3040 => Err(OzError::InvalidFormat(
            "Wwise Opus (0x3040) codec is not yet decoded natively".into(),
        )),
        _ => decode_container_bytes_symphonia(wem_bytes.to_vec(), "wav"),
    }
}

/// Serialize a [`WavPcm`] buffer into a canonical RIFF WAVE PCM16 byte stream.
pub fn encode_wav_pcm16(pcm: &WavPcm) -> Vec<u8> {
    let ch = pcm.channels.max(1);
    let sr = pcm.sample_rate.max(1);
    let bits_per_sample = 16u16;
    let block_align = ch * (bits_per_sample / 8);
    let byte_rate = sr.saturating_mul(u32::from(block_align));
    let data_bytes = (pcm.samples.len() * 2).min(u32::MAX as usize - 36) as u32;
    let riff_size = 36u32.saturating_add(data_bytes);

    let mut out = Vec::with_capacity(44 + data_bytes as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&riff_size.to_le_bytes());
    out.extend_from_slice(b"WAVE");
    out.extend_from_slice(b"fmt ");
    out.extend_from_slice(&16u32.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes()); // PCM
    out.extend_from_slice(&ch.to_le_bytes());
    out.extend_from_slice(&sr.to_le_bytes());
    out.extend_from_slice(&byte_rate.to_le_bytes());
    out.extend_from_slice(&block_align.to_le_bytes());
    out.extend_from_slice(&bits_per_sample.to_le_bytes());
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data_bytes.to_le_bytes());
    let sample_cap = (data_bytes as usize) / 2;
    for &s in &pcm.samples[..sample_cap] {
        out.extend_from_slice(&s.to_le_bytes());
    }
    out
}

/// Decode raw `.wem` bytes straight into complete RIFF PCM16 `.wav` bytes.
pub fn decode_wem_to_wav(wem_bytes: &[u8]) -> Result<Vec<u8>> {
    let pcm = decode_wem_to_pcm(wem_bytes)?;
    Ok(encode_wav_pcm16(&pcm))
}

/// Decode a batch of `(src_wem, dst_wav)` file paths in parallel via Rayon.
pub fn decode_wem_files_parallel(
    jobs: &[(PathBuf, PathBuf)],
    delete_source: bool,
) -> DecodeBatchStats {
    let t0 = Instant::now();
    let decoded = AtomicUsize::new(0);
    let failed = AtomicUsize::new(0);

    jobs.par_iter().for_each(|(src, dst)| {
        let res = (|| -> Result<()> {
            let raw = fs::read(src)?;
            let wav = decode_wem_to_wav(&raw)?;
            if let Some(par) = dst.parent() {
                fs::create_dir_all(par)?;
            }
            fs::write(dst, &wav)?;
            if delete_source && dst != src {
                let _ = fs::remove_file(src);
            }
            Ok(())
        })();
        match res {
            Ok(()) => {
                decoded.fetch_add(1, Ordering::Relaxed);
            }
            Err(_) => {
                failed.fetch_add(1, Ordering::Relaxed);
            }
        }
    });

    DecodeBatchStats {
        decoded: decoded.load(Ordering::Relaxed),
        failed: failed.load(Ordering::Relaxed),
        elapsed_ms: t0.elapsed().as_secs_f64() * 1000.0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn build_riff_with_fmt_and_data(fmt: &[u8], data: &[u8]) -> Vec<u8> {
        let total = 4 + 8 + fmt.len() + (fmt.len() & 1) + 8 + data.len() + (data.len() & 1);
        let mut out = Vec::with_capacity(8 + total);
        out.extend_from_slice(b"RIFF");
        out.extend_from_slice(&(total as u32).to_le_bytes());
        out.extend_from_slice(b"WAVE");
        out.extend_from_slice(b"fmt ");
        out.extend_from_slice(&(fmt.len() as u32).to_le_bytes());
        out.extend_from_slice(fmt);
        if (fmt.len() & 1) != 0 {
            out.push(0);
        }
        out.extend_from_slice(b"data");
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(data);
        if (data.len() & 1) != 0 {
            out.push(0);
        }
        out
    }

    #[test]
    fn encodes_and_decodes_synthetic_pcm_wav_roundtrip() {
        let src_pcm = WavPcm {
            sample_rate: 48_000,
            channels: 2,
            samples: vec![0, 1234, -1234, 16000, -16000, 32767],
        };
        let wav = encode_wav_pcm16(&src_pcm);
        assert_eq!(&wav[..4], b"RIFF");
        assert_eq!(find_riff_fmt_tag(&wav), Some(1));

        let decoded = decode_wem_to_pcm(&wav).unwrap();
        assert_eq!(decoded.sample_rate, 48_000);
        assert_eq!(decoded.channels, 2);
        assert_eq!(decoded.samples, src_pcm.samples);
    }

    #[test]
    fn decodes_wwise_ima_adpcm_0x0002_and_0x8311() {
        for tag in [0x0002u16, 0x8311u16] {
            let channels = 2u16;
            let sample_rate = 24_000u32;
            let per_ch = 36usize;
            let block_align = (per_ch * usize::from(channels)) as u16;
            let mut fmt = Vec::new();
            fmt.extend_from_slice(&tag.to_le_bytes());
            fmt.extend_from_slice(&channels.to_le_bytes());
            fmt.extend_from_slice(&sample_rate.to_le_bytes());
            fmt.extend_from_slice(&(sample_rate * u32::from(block_align)).to_le_bytes());
            fmt.extend_from_slice(&block_align.to_le_bytes());
            fmt.extend_from_slice(&4u16.to_le_bytes());

            let mut data = vec![0u8; usize::from(block_align)];
            // Ch 0 predictor = 1000, step_index = 10
            data[0..2].copy_from_slice(&1000i16.to_le_bytes());
            data[2] = 10;
            data[4] = 0x13;
            // Ch 1 predictor = -1000, step_index = 10
            data[per_ch..per_ch + 2].copy_from_slice(&(-1000i16).to_le_bytes());
            data[per_ch + 2] = 10;
            data[per_ch + 4] = 0x9B;

            let wem = build_riff_with_fmt_and_data(&fmt, &data);
            let pcm = decode_wem_to_pcm(&wem).unwrap();
            assert_eq!(pcm.sample_rate, sample_rate);
            assert_eq!(pcm.channels, channels);
            assert_eq!(pcm.samples.len(), (1 + 32 * 2) * 2);
            assert_eq!(pcm.samples[0], 1000);
            assert_eq!(pcm.samples[1], -1000);
            assert_ne!(pcm.samples[2], pcm.samples[0]);
            assert_ne!(pcm.samples[3], pcm.samples[1]);
        }
    }

    #[test]
    fn decodes_wave_format_extensible_0xfffe_pcm16() {
        let mut fmt = Vec::new();
        fmt.extend_from_slice(&0xFFFEu16.to_le_bytes()); // WAVE_FORMAT_EXTENSIBLE
        fmt.extend_from_slice(&2u16.to_le_bytes()); // channels
        fmt.extend_from_slice(&44_100u32.to_le_bytes()); // sample rate
        fmt.extend_from_slice(&(44_100u32 * 4).to_le_bytes()); // byte rate
        fmt.extend_from_slice(&4u16.to_le_bytes()); // block align
        fmt.extend_from_slice(&16u16.to_le_bytes()); // bits per sample
        fmt.extend_from_slice(&22u16.to_le_bytes()); // cbSize
        fmt.extend_from_slice(&16u16.to_le_bytes()); // wValidBitsPerSample
        fmt.extend_from_slice(&3u32.to_le_bytes()); // dwChannelMask
        // KSDATAFORMAT_SUBTYPE_PCM (starts with 0x0001)
        fmt.extend_from_slice(&[
            0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10, 0x00, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38,
            0x9B, 0x71,
        ]);

        let expected = [0i16, 4000, -4000, 12000];
        let mut data = Vec::new();
        for s in expected {
            data.extend_from_slice(&s.to_le_bytes());
        }
        let wem = build_riff_with_fmt_and_data(&fmt, &data);
        let pcm = decode_wem_to_pcm(&wem).unwrap();
        assert_eq!(pcm.sample_rate, 44_100);
        assert_eq!(pcm.channels, 2);
        assert_eq!(pcm.samples, expected);
    }

    #[test]
    fn rejects_invalid_wem_header_cleanly() {
        assert!(decode_wem_to_pcm(b"NOT_RIFF_DATA").is_err());
    }
}
