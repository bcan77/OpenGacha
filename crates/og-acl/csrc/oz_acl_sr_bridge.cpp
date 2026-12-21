// MIT-licensed bridge for Honkai: Star Rail ACL v1.x (`0xAC10AC10`) decompression.
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <limits>
#include <new>

#define RTM_NO_DEPRECATION
#define ACL_ON_ASSERT_THROW
#define RTM_ON_ASSERT_THROW

#include <acl/core/ansi_allocator.h>
#include <acl/decompression/default_output_writer.h>
#include <acl/algorithm/uniformly_sampled/decoder.h>

using namespace acl;
using namespace acl::uniformly_sampled;

struct OzAclSrClipOut {
    float* times;
    int32_t times_count;
    float* values;
    int32_t values_count;
    uint32_t frame_stride;
    uint32_t num_bones;
    uint32_t has_scale;
    uint32_t const_float_count;
};

namespace {

struct SRDecompressionSettings : public DefaultDecompressionSettings {
    constexpr bool is_rotation_format_supported(rotation_format8 format) const {
        return format == rotation_format8::quatf_variable;
    }
    constexpr rotation_format8 get_rotation_format(rotation_format8 /*format*/) const {
        return rotation_format8::quatf_variable;
    }
};

struct SRWriter : public OutputWriter {
    SRWriter(float* values, size_t capacity)
        : m_values(values)
        , m_capacity(capacity)
        , m_index(0) {}

    void write_bone_rotation(uint16_t /*bone_index*/, rtm::quatf_arg0 rotation) {
        if (m_index + 4 <= m_capacity) {
            rtm::quat_store(rotation, &m_values[m_index]);
        }
        m_index += 4;
    }

    void write_bone_translation(uint16_t /*bone_index*/, rtm::vector4f_arg0 translation) {
        if (m_index + 3 <= m_capacity) {
            rtm::vector_store3(translation, &m_values[m_index]);
        }
        m_index += 3;
    }

    void write_bone_scale(uint16_t /*bone_index*/, rtm::vector4f_arg0 scale) {
        if (m_index + 3 <= m_capacity) {
            rtm::vector_store3(scale, &m_values[m_index]);
        }
        m_index += 3;
    }

    void write_constant_track(const uint8_t* data, uint16_t byte_size, const uint8_t* buf_start, size_t buf_len) {
        if (byte_size == 0 || data == nullptr) {
            return;
        }
        const size_t floats = static_cast<size_t>(byte_size) / 4;
        const size_t safe_bytes = floats * 4;
        const uintptr_t s_addr = reinterpret_cast<uintptr_t>(buf_start);
        const uintptr_t p_addr = reinterpret_cast<uintptr_t>(data);
        if (p_addr >= s_addr && (p_addr - s_addr) <= buf_len && safe_bytes <= (buf_len - (p_addr - s_addr))) {
            if (m_index + floats <= m_capacity) {
                std::memmove(&m_values[m_index], data, safe_bytes);
            }
        }
        m_index += floats;
    }

    float* m_values;
    size_t m_capacity;
    size_t m_index;
};

struct AlignedBuffer {
    uint8_t* raw = nullptr;
    uint8_t* ptr = nullptr;
    size_t size = 0;

    AlignedBuffer(const uint8_t* src, size_t len) : size(len) {
        raw = static_cast<uint8_t*>(std::malloc(len + 16));
        if (!raw) {
            return;
        }
        const uintptr_t addr = reinterpret_cast<uintptr_t>(raw);
        ptr = reinterpret_cast<uint8_t*>((addr + 15u) & ~static_cast<uintptr_t>(15u));
        std::memcpy(ptr, src, len);
    }

    ~AlignedBuffer() {
        std::free(raw);
    }

    AlignedBuffer(const AlignedBuffer&) = delete;
    AlignedBuffer& operator=(const AlignedBuffer&) = delete;
};

void write_err(char* err_buf, int32_t err_buf_len, const char* msg) {
    if (!err_buf || err_buf_len <= 0) {
        return;
    }
    const size_t max_copy = static_cast<size_t>(err_buf_len - 1);
    const size_t len = msg ? std::strlen(msg) : 0;
    const size_t n = len < max_copy ? len : max_copy;
    if (n > 0) {
        std::memcpy(err_buf, msg, n);
    }
    err_buf[n] = '\0';
}

} // namespace

extern "C" int32_t oz_acl_decompress_sr(
    const uint8_t* clip_data,
    int32_t clip_size,
    OzAclSrClipOut* out,
    char* err_buf,
    int32_t err_buf_len
) {
    if (!out) {
        write_err(err_buf, err_buf_len, "SR ACL output pointer is null");
        return -1;
    }
    std::memset(out, 0, sizeof(*out));
    if (!clip_data || clip_size <= 0) {
        return 0;
    }
    if (clip_size < 16) {
        write_err(err_buf, err_buf_len, "SR ACL clip buffer is truncated (< 16 bytes)");
        return -2;
    }

    try {
        const size_t buf_len = static_cast<size_t>(clip_size);
        AlignedBuffer aligned(clip_data, buf_len);
        if (!aligned.ptr) {
            write_err(err_buf, err_buf_len, "SR ACL aligned allocation failed");
            return -3;
        }

        ErrorResult error;
        const CompressedClip* compressed_clip = make_compressed_clip(aligned.ptr, &error);
        if (!error.empty() || !compressed_clip) {
            write_err(err_buf, err_buf_len, error.empty() ? "Invalid SR ACL compressed clip" : error.c_str());
            return -4;
        }
        if (compressed_clip->get_size() > buf_len || compressed_clip->get_size() < sizeof(CompressedClip) + sizeof(ClipHeader)) {
            write_err(err_buf, err_buf_len, "SR ACL clip header size exceeds buffer");
            return -5;
        }

        ANSIAllocator allocator;
        auto context = make_decompression_context<SRDecompressionSettings>(allocator);
        if (!context) {
            write_err(err_buf, err_buf_len, "SR ACL failed to allocate decompression context");
            return -6;
        }

        context->initialize(*compressed_clip);
        if (!context->is_initialized()) {
            deallocate_type(allocator, context);
            write_err(err_buf, err_buf_len, "SR ACL decompression context failed to initialize");
            return -7;
        }

        const ClipHeader& header = get_clip_header(*compressed_clip);
        const uint32_t num_samples = header.num_samples;
        const size_t const_floats = static_cast<size_t>(header.const_curve_count) / 4;
        // Exact floats written per sample by AnimeStudio.ACL.SR patched decoder:
        //   rotation_count * 4 + translation_count * 3 + (const_curve_count / 4)
        // (scale loop is disabled in SR's decoder; keep bounds check safe regardless).
        const size_t exact_stride =
            static_cast<size_t>(header.rotation_count) * 4u
            + static_cast<size_t>(header.translation_count) * 3u
            + const_floats;

        if (num_samples == 0 || exact_stride == 0) {
            deallocate_type(allocator, context);
            out->num_bones = header.num_bones;
            out->has_scale = header.has_scale ? 1u : 0u;
            out->const_float_count = static_cast<uint32_t>(const_floats);
            return 0;
        }

        const size_t max_i32 = static_cast<size_t>(std::numeric_limits<int32_t>::max());
        if (num_samples > max_i32 || exact_stride > max_i32 || exact_stride > (max_i32 / num_samples)) {
            deallocate_type(allocator, context);
            write_err(err_buf, err_buf_len, "SR ACL decompressed output exceeds i32 capacity");
            return -8;
        }

        const size_t total_values = static_cast<size_t>(num_samples) * exact_stride;
        float* times = static_cast<float*>(std::malloc(static_cast<size_t>(num_samples) * sizeof(float)));
        float* values = static_cast<float*>(std::calloc(total_values, sizeof(float)));
        if (!times || !values) {
            std::free(times);
            std::free(values);
            deallocate_type(allocator, context);
            write_err(err_buf, err_buf_len, "SR ACL output allocation failed");
            return -9;
        }

        const float step = (header.sample_rate > 0.0f) ? rtm::scalar_reciprocal(header.sample_rate) : 0.0f;
        const uint8_t* const_ptr = header.get_constant_track_data();
        SRWriter writer(values, total_values);

        for (uint32_t sample_index = 0; sample_index < num_samples; ++sample_index) {
            const float sample_time = static_cast<float>(sample_index) * step;
            times[sample_index] = sample_time;
            writer.m_index = static_cast<size_t>(sample_index) * exact_stride;
            context->seek(sample_time, sample_rounding_policy::none);
            context->decompress_pose(writer);
            writer.write_constant_track(const_ptr, header.const_curve_count, aligned.ptr, buf_len);
        }

        deallocate_type(allocator, context);

        out->times = times;
        out->times_count = static_cast<int32_t>(num_samples);
        out->values = values;
        out->values_count = static_cast<int32_t>(total_values);
        out->frame_stride = static_cast<uint32_t>(exact_stride);
        out->num_bones = header.num_bones;
        out->has_scale = header.has_scale ? 1u : 0u;
        out->const_float_count = static_cast<uint32_t>(const_floats);
        return 0;
    } catch (const std::exception& exc) {
        write_err(err_buf, err_buf_len, exc.what());
        return -10;
    } catch (...) {
        write_err(err_buf, err_buf_len, "SR ACL decompression threw an unknown C++ exception");
        return -11;
    }
}

extern "C" void oz_acl_free_sr_clip(OzAclSrClipOut* out) {
    if (!out) {
        return;
    }
    std::free(out->times);
    std::free(out->values);
    std::memset(out, 0, sizeof(*out));
}
