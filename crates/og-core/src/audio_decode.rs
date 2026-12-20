//! Pure-Rust Wwise `.wem` (Vorbis / PCM / ADPCM) to PCM16 `.wav` decoder.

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

fn find_riff_fmt_tag(data: &[u8]) -> Option<u16> {
    if data.len() < 20 {
        return None;
    }
    let big_endian = match &data[..4] {
        b"RIFF" => false,
        b"RIFX" => true,
        _ => return None,
    };
    let read_u32 = |off: usize| -> Option<u32> {
        let s: [u8; 4] = data.get(off..off + 4)?.try_into().ok()?;
        Some(if big_endian {
            u32::from_be_bytes(s)
        } else {
            u32::from_le_bytes(s)
        })
    };
    let read_u16 = |off: usize| -> Option<u16> {
        let s: [u8; 2] = data.get(off..off + 2)?.try_into().ok()?;
        Some(if big_endian {
            u16::from_be_bytes(s)
        } else {
            u16::from_le_bytes(s)
        })
    };

    let mut pos = 12usize;
    while pos + 8 <= data.len() {
        let cid = &data[pos..pos + 4];
        let csz = read_u32(pos + 4)? as usize;
        if cid == b"fmt " {
            return read_u16(pos + 8);
        }
        let step = 8usize.checked_add(csz)?.checked_add(csz & 1)?;
        pos = pos.checked_add(step)?;
    }
    None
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

/// Decode a Wwise `.wem` payload (Vorbis `0xFFFF`, PCM, IEEE Float, or ADPCM) into PCM16.
pub fn decode_wem_to_pcm(wem_bytes: &[u8]) -> Result<WavPcm> {
    let ftag = find_riff_fmt_tag(wem_bytes)
        .ok_or_else(|| OzError::InvalidFormat("Input is not a valid RIFF/RIFX .wem".into()))?;

    if ftag == 0xFFFF {
        let mut last_err = OzError::InvalidFormat("WEM Vorbis decode failed".into());
        for (use_aotuv, inline_full) in [(true, false), (false, false), (false, true)] {
            match wem_vorbis_to_ogg(wem_bytes, use_aotuv, inline_full)
                .and_then(|ogg| decode_container_bytes_symphonia(ogg, "ogg"))
            {
                Ok(pcm) => return Ok(pcm),
                Err(e) => last_err = e,
            }
        }
        return Err(last_err);
    }

    if ftag == 0x3040 {
        return Err(OzError::InvalidFormat(
            "Wwise Opus (0x3040) codec is not yet decoded natively".into(),
        ));
    }

    decode_container_bytes_symphonia(wem_bytes.to_vec(), "wav")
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
    fn rejects_invalid_wem_header_cleanly() {
        assert!(decode_wem_to_pcm(b"NOT_RIFF_DATA").is_err());
    }
}
