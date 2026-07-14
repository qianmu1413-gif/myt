#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
OUTPUT=${1:-"$SCRIPT_DIR/build/init"}
CLANG=${CLANG:-clang}
LLD=${LLD:-"$HOME/.rustup/toolchains/stable-aarch64-apple-darwin/lib/rustlib/aarch64-apple-darwin/bin/rust-lld"}

mkdir -p "$(dirname -- "$OUTPUT")"
"$CLANG" --target=aarch64-linux-gnu -Os -ffreestanding -fno-stack-protector \
  -fno-unwind-tables -fno-asynchronous-unwind-tables -nostdlib \
  -c "$SCRIPT_DIR/start.S" -o "$SCRIPT_DIR/build/start.o"
"$CLANG" --target=aarch64-linux-gnu -Os -ffreestanding -fno-stack-protector \
  -fno-unwind-tables -fno-asynchronous-unwind-tables -nostdlib \
  -c "$SCRIPT_DIR/main.c" -o "$SCRIPT_DIR/build/main.o"
"$LLD" -flavor gnu -m aarch64elf -static -e _start \
  -o "$OUTPUT" "$SCRIPT_DIR/build/start.o" "$SCRIPT_DIR/build/main.o"
chmod 755 "$OUTPUT"
