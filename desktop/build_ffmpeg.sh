#!/usr/bin/env bash
# Public distribution: build LGPL-only FFmpeg from exact upstream source,
# no GPL external codec libs, and ship its source archive with the release.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=7.1.1
mkdir -p ffmpeg-build
cd ffmpeg-build
curl --retry 3 -fL "https://github.com/FFmpeg/FFmpeg/archive/refs/tags/n$VERSION.tar.gz" -o "ffmpeg-$VERSION.tar.gz"
tar -xf "ffmpeg-$VERSION.tar.gz"
cd "FFmpeg-n$VERSION"
printf "%s\n" "$VERSION" > VERSION
extra=(--disable-autodetect)
exe=ffmpeg
case "$(uname -s)" in MINGW*|MSYS*|UCRT*) extra+=(--target-os=mingw32 --arch=x86_64 --extra-ldflags=-static); exe=ffmpeg.exe;; esac
./configure --disable-gpl --disable-nonfree --disable-doc --disable-debug --disable-ffplay --disable-ffprobe --disable-shared --enable-static --disable-x86asm --disable-hwaccels --disable-devices --disable-network --disable-encoders --enable-encoder=flac,pcm_s16le --disable-muxers --enable-muxer=flac,wav --disable-decoders --enable-decoder='aac,aac_latm,ac3,eac3,alac,amrnb,amrwb,ape,dca,flac,mp3,mp3float,mp3adu,mp3adufloat,mp2,mp2float,opus,vorbis,wavpack,wmav1,wmav2,wmapro,wmalossless,speex,gsm,gsm_ms,adpcm*,pcm*,atrac*,truehd,mlp,tta,ra_144,ra_288' "${extra[@]}"
make -j4 "$exe"
"./$exe" -version
