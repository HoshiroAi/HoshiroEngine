#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Распаковка только сверенных архивов. В готовый комплект войдут статические
# декодеры и их лицензии. Установка чего-либо в систему не требуется.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
if [[ $# == 2 && $1 == fetch ]]; then
    mkdir -p -- "$2"
    cd "$2"
    for pair in madler/zlib:v1.3.2 pnggroup/libpng:v1.6.59 libjpeg-turbo/libjpeg-turbo:3.2.1 webmproject/libwebp:v1.6.0; do
        repo=${pair%:*}
        tag=${pair#*:}
        file=${repo##*/}-$tag.tar.gz
        if [[ ! -e $file ]]; then
            curl -q --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
                "https://codeload.github.com/$repo/tar.gz/refs/tags/$tag" -o "$file"
        fi
    done
    sha256sum -c "$here/codecs.sha256"
    exit
fi
if [[ $# != 3 || ( $1 != linux && $1 != windows ) || -e $3 || -L $3 ]]; then
    echo 'bash codecs.sh fetch АРХИВЫ  или  bash codecs.sh linux|windows АРХИВЫ НОВЫЙ_КАТАЛОГ' >&2
    exit 2
fi
archives=$(realpath -- "$2")
(cd "$archives" && sha256sum -c "$here/codecs.sha256")
mkdir -p -- "$3"
work=$(realpath -- "$3")
cd "$work"
prefix="$work/install"
mkdir -p vendor/{lib,include/webp,licenses}
export SOURCE_DATE_EPOCH=1782864000
opts=(-DCMAKE_BUILD_TYPE=Release -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_POLICY_VERSION_MINIMUM=3.10
    -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY)
if [[ $1 == windows ]]; then
    opts+=(-DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86_64 -DCMAKE_C_COMPILER=x86_64-w64-mingw32-gcc
        -DCMAKE_RC_COMPILER=x86_64-w64-mingw32-windres -DCMAKE_CXX_COMPILER=x86_64-w64-mingw32-g++)
fi
build() {
    local name=$1
    shift
    mkdir "$name"
    tar -xzf "$archives/$name"-*.tar.gz --strip-components=1 -C "$name"
    cmake -S "$name" -B "$name-out" "${opts[@]}" "$@"
    cmake --build "$name-out" --parallel "${BLOOD_JOBS:-3}"
    cmake --install "$name-out"
}
copy_lib() {
    local f
    for f in "${@:2}"; do
        if [[ -f $prefix/lib/$f.a ]]; then
            cp "$prefix/lib/$f.a" "vendor/lib/libhs$1.a"
            return
        fi
    done
    echo "Не найдена библиотека $1" >&2
    exit 1
}
build zlib -DZLIB_BUILD_SHARED=OFF -DZLIB_BUILD_TESTING=OFF
copy_lib z libz libzlibstatic libzlibstatic-ng zlibstatic libzs
build libpng -DPNG_SHARED=OFF -DPNG_TESTS=OFF -DPNG_TOOLS=OFF \
    -DZLIB_LIBRARY="$work/vendor/lib/libhsz.a" -DZLIB_INCLUDE_DIR="$prefix/include"
copy_lib png libpng16 libpng16_static libpng_static libpng
build libjpeg-turbo -DENABLE_SHARED=OFF -DWITH_TURBOJPEG=OFF -DWITH_TOOLS=OFF -DWITH_TESTS=OFF -DWITH_SIMD=OFF
copy_lib jpeg libjpeg libjpeg-static jpeg-static
build libwebp -DBUILD_SHARED_LIBS=OFF -DWEBP_ENABLE_SIMD=OFF -DWEBP_USE_THREAD=OFF \
    -DWEBP_BUILD_ANIM_UTILS=OFF -DWEBP_BUILD_CWEBP=OFF -DWEBP_BUILD_DWEBP=OFF \
    -DWEBP_BUILD_GIF2WEBP=OFF -DWEBP_BUILD_IMG2WEBP=OFF -DWEBP_BUILD_VWEBP=OFF \
    -DWEBP_BUILD_WEBPINFO=OFF -DWEBP_BUILD_LIBWEBPMUX=OFF -DWEBP_BUILD_WEBPMUX=OFF -DWEBP_BUILD_EXTRAS=OFF
for file in webpdemux webp sharpyuv; do copy_lib "$file" "lib$file"; done
cp -L "$prefix"/include/{jpeglib,jconfig,jmorecfg,jerror,png,pngconf,pnglibconf,zlib,zconf}.h vendor/include/
cp -L "$prefix"/include/webp/{decode,demux,mux_types,types}.h vendor/include/webp/
cp zlib/LICENSE vendor/licenses/zlib.txt
cp libpng/LICENSE vendor/licenses/libpng.txt
cp libjpeg-turbo/LICENSE.md vendor/licenses/libjpeg-turbo.md
cp libjpeg-turbo/README.ijg vendor/licenses/README.ijg
cp libwebp/COPYING vendor/licenses/libwebp.txt
cp libwebp/PATENTS vendor/licenses/libwebp-PATENTS
cp "$here/codecs.sha256" vendor/licenses/
printf '%s\n' "$1" >vendor/target
sha256sum vendor/lib/*.a
