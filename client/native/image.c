// SPDX-License-Identifier: Apache-2.0
// Тонкий слой кодеков. Размеры проверяются до выделения растра, второй
// вызов сверяет ёмкость заново. Буфер и его срок жизни задаёт Blood.
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>
#include <jpeglib.h>
#include <png.h>
#include <webp/decode.h>
#include <webp/demux.h>

static int dimensions(uint32_t *info, uint32_t w, uint32_t h, size_t capacity) {
    if (!w || !h) return 0;
    if (w > 65535 || h > 65535 || (uint64_t)w*h > 16777216) return -1;
    if (capacity && capacity != (size_t)w*h*3) return 0;
    info[0] = w;
    info[1] = h;
    info[2] = 1;
    return 1;
}

static uint32_t word(const uint8_t *p, int little) {
    return little ? p[0] | p[1]<<8 : p[1] | p[0]<<8;
}

// Только тег ориентации IFD0 из EXIF. Не обходим списки каталогов,
// миниатюры, геоданные или другие метаданные.
static uint32_t orientation(const uint8_t *s, size_t n) {
    if (n >= 6 && !memcmp(s, "Exif\0\0", 6)) {
        s += 6;
        n -= 6;
    }
    if (n < 10 || (memcmp(s,"II",2) && memcmp(s,"MM",2))) return 1;
    int le = *s == 'I';
    if (word(s+2,le) != 42) return 1;
    uint32_t pos = word(s+(le ? 4 : 6),le) | word(s+(le ? 6 : 4),le)<<16;
    if (pos < 8 || pos > n-2) return 1;
    uint32_t count = word(s+pos,le);
    pos += 2;
    for (; count && n-pos >= 12; count--, pos+=12) {
        if (word(s+pos,le) != 274 || word(s+pos+2,le) != 3 ||
            word(s+pos+(le ? 4 : 6),le) != 1 || word(s+pos+(le ? 6 : 4),le) != 0) continue;
        uint32_t v = word(s+pos+8,le);
        return v >= 1 && v <= 8 ? v : 1;
    }
    return 1;
}

struct source { const uint8_t *p; size_t left; };
static void png_bytes(png_structp p, png_bytep out, png_size_t n) {
    struct source *src = png_get_io_ptr(p);
    if (n > src->left) png_error(p, "EOF");
    memcpy(out, src->p, n);
    src->p += n;
    src->left -= n;
}
static void png_fail(png_structp p, png_const_charp msg) {
    (void)msg;
    png_longjmp(p, 1);
}
static void png_note(png_structp p, png_const_charp msg) { (void)p; (void)msg; }

static int png_rgb(const uint8_t *s, size_t n, uint32_t *v, uint8_t *out, size_t cap) {
    png_structp p = png_create_read_struct(PNG_LIBPNG_VER_STRING, NULL, png_fail, png_note);
    if (!p) return 0;
    png_infop meta = png_create_info_struct(p);
    if (!meta || setjmp(png_jmpbuf(p))) {
        png_destroy_read_struct(&p, &meta, NULL);
        return 0;
    }
    struct source src = {s,n};
    png_set_read_fn(p, &src, png_bytes);
    png_set_user_limits(p, 65535, 65535);
    png_set_chunk_malloc_max(p, 1048576);
    png_set_chunk_cache_max(p, 64);
    // Данные профилей и текст не используются. Не разворачиваем их в RAM.
    static const png_byte skip[] = "iCCP\0zTXt\0tEXt\0iTXt";
    png_set_keep_unknown_chunks(p, PNG_HANDLE_CHUNK_NEVER, skip, 4);
    png_read_info(p, meta);
    int status = dimensions(v, png_get_image_width(p,meta), png_get_image_height(p,meta), cap);
    if (status == 1) {
        png_bytep exif = NULL;
        png_uint_32 length = 0;
        if (png_get_eXIf_1(p,meta,&length,&exif)) v[2] = orientation(exif,length);
    }
    if (status == 1 && cap) {
        int type = png_get_color_type(p, meta), depth = png_get_bit_depth(p, meta);
        if (type == PNG_COLOR_TYPE_PALETTE) png_set_palette_to_rgb(p);
        if (type == PNG_COLOR_TYPE_GRAY && depth < 8) png_set_expand_gray_1_2_4_to_8(p);
        if (depth == 16 && type != PNG_COLOR_TYPE_GRAY) png_set_strip_16(p);
        if (type == PNG_COLOR_TYPE_GRAY_ALPHA || (type == PNG_COLOR_TYPE_GRAY && depth < 16))
            png_set_gray_to_rgb(p);
        png_set_strip_alpha(p);
        int passes = png_set_interlace_handling(p);
        png_read_update_info(p, meta);
        int gray16 = type == PNG_COLOR_TYPE_GRAY && depth == 16;
        if (png_get_rowbytes(p, meta) != v[0]*(gray16 ? 2u : 3u)) png_error(p,"RGB");
        for (int pass=0; pass<passes; ++pass)
            for (size_t y=0; y<v[1]; ++y) png_read_row(p,out+y*v[0]*3,NULL);
        // У 16-битного серого режима при переводе в RGB насыщение с 255.
        if (gray16) for (size_t y=0; y<v[1]; ++y) {
            uint8_t *row = out+y*v[0]*3;
            for (size_t x=v[0]; x--;) {
                uint8_t g = row[2*x] ? 255 : row[2*x+1];
                memset(row+3*x,g,3);
            }
        }
        png_read_end(p,NULL);
    }
    png_destroy_read_struct(&p, &meta, NULL);
    return status;
}

struct jpeg_errors { struct jpeg_error_mgr errors; jmp_buf jump; };
static void jpeg_fail(j_common_ptr d) { longjmp(((struct jpeg_errors *)d->err)->jump, 1); }
static void jpeg_note(j_common_ptr d) { (void)d; }

static int jpeg_rgb(const uint8_t *s, size_t n, uint32_t *v, uint8_t *out, size_t cap) {
    struct jpeg_decompress_struct d = {0};
    struct jpeg_errors error;
    d.err = jpeg_std_error(&error.errors);
    error.errors.error_exit = jpeg_fail;
    error.errors.output_message = jpeg_note;
    if (setjmp(error.jump)) {
        jpeg_destroy_decompress(&d);
        return 0;
    }
    jpeg_create_decompress(&d);
    jpeg_mem_src(&d,s,(unsigned long)n);
    jpeg_save_markers(&d,JPEG_APP0+1,65535);
    if (jpeg_read_header(&d,TRUE) != JPEG_HEADER_OK || d.data_precision != 8) jpeg_fail((j_common_ptr)&d);
    int status = dimensions(v, d.image_width, d.image_height, cap);
    if (status == 1) for (jpeg_saved_marker_ptr a=d.marker_list; a; a=a->next) {
        if (a->data_length >= 6 && !memcmp(a->data,"Exif\0\0",6)) {
            v[2] = orientation(a->data,a->data_length);
            break;
        }
    }
    if (status == 1 && cap) {
        int cmyk = d.jpeg_color_space == JCS_CMYK || d.jpeg_color_space == JCS_YCCK;
        d.out_color_space = cmyk ? JCS_CMYK : JCS_RGB;
        if (!jpeg_start_decompress(&d) || d.output_width != v[0] || d.output_height != v[1] ||
            d.output_components != (cmyk ? 4 : 3)) jpeg_fail((j_common_ptr)&d);
        JSAMPARRAY tmp = cmyk ? (*d.mem->alloc_sarray)((j_common_ptr)&d,JPOOL_IMAGE,v[0]*4,1) : NULL;
        while (d.output_scanline < d.output_height) {
            JSAMPROW row = out+(size_t)d.output_scanline*v[0]*3;
            if (jpeg_read_scanlines(&d,cmyk ? tmp : &row,1) != 1) jpeg_fail((j_common_ptr)&d);
            if (cmyk) for (size_t x=0; x<v[0]; ++x)
                for (int i=0; i<3; ++i) row[3*x+i] = (uint8_t)((tmp[0][4*x+i]*tmp[0][4*x+3]+127)/255);
        }
        if (!jpeg_finish_decompress(&d) || d.err->num_warnings) status = 0;
    }
    jpeg_destroy_decompress(&d);
    return status;
}

static int webp_rgb(const uint8_t *s, size_t n, uint32_t *v, uint8_t *out, size_t cap) {
    WebPBitstreamFeatures f;
    if (WebPGetFeatures(s,n,&f) != VP8_STATUS_OK) return 0;
    int status = dimensions(v,f.width,f.height,cap);
    if (status != 1) return status;
    WebPData data = {s,n};
    WebPDemuxer *demux = WebPDemux(&data);
    if (!demux) return 0;
    WebPChunkIterator it;
    if (WebPDemuxGetChunk(demux,"EXIF",1,&it)) {
        v[2] = orientation(it.chunk.bytes,it.chunk.size);
        WebPDemuxReleaseChunkIterator(&it);
    }
    WebPDemuxDelete(demux);
    if (!cap) return 1;
    if (!f.has_animation) return WebPDecodeRGBInto(s,n,out,cap,f.width*3) != NULL;
    WebPAnimDecoder *anim = WebPAnimDecoderNew(&data,NULL);
    if (!anim) return 0;
    int stamp;
    uint8_t *rgba;
    WebPAnimInfo info;
    status = WebPAnimDecoderGetInfo(anim,&info) && info.canvas_width == v[0] &&
        info.canvas_height == v[1] && WebPAnimDecoderGetNext(anim,&rgba,&stamp);
    if (status) for (size_t i=0; i<cap/3; ++i) memcpy(out+3*i,rgba+4*i,3);
    WebPAnimDecoderDelete(anim);
    return status;
}

int32_t hs_image(const uint8_t *s, size_t n, uint32_t *info, size_t count, uint8_t *out, size_t cap) {
    if (!s || n < 8 || n > 12582912 || !info || count != 3 || (cap && !out)) return 0;
    if (!png_sig_cmp(s,0,8)) return png_rgb(s,n,info,out,cap);
    if (s[0] == 255 && s[1] == 216) return jpeg_rgb(s,n,info,out,cap);
    if (n >= 12 && !memcmp(s,"RIFF",4) && !memcmp(s+8,"WEBP",4)) return webp_rgb(s,n,info,out,cap);
    return 0;
}
