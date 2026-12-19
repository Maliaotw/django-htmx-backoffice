#!/usr/bin/env sh
# 下載固定版本的 Tailwind standalone CLI 與 DaisyUI 外掛，編譯 CSS。不需要 Node。
#   scripts/build-css.sh          編譯一次（壓縮）
#   scripts/build-css.sh --watch  開發時監看
set -eu
TAILWIND_VERSION="${TAILWIND_VERSION:-v4.3.5}"
DAISYUI_VERSION="${DAISYUI_VERSION:-v5.8.3}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN_DIR="$ROOT/.bin"
SRC="$ROOT/backoffice/interfaces/web/static_src"
OUT="$ROOT/backoffice/interfaces/web/static/css/app.css"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) TW_ASSET=tailwindcss-linux-x64 ;;
  Linux-aarch64) TW_ASSET=tailwindcss-linux-arm64 ;;
  Darwin-arm64) TW_ASSET=tailwindcss-macos-arm64 ;;
  Darwin-x86_64) TW_ASSET=tailwindcss-macos-x64 ;;
  *) echo "不支援的平台：$(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac

mkdir -p "$BIN_DIR" "$SRC/vendor"
TW="$BIN_DIR/tailwindcss-$TAILWIND_VERSION"
if [ ! -x "$TW" ]; then
  curl -fsSL -o "$TW" "https://github.com/tailwindlabs/tailwindcss/releases/download/$TAILWIND_VERSION/$TW_ASSET"
  chmod +x "$TW"
fi
for f in daisyui.mjs daisyui-theme.mjs; do
  if [ ! -f "$SRC/vendor/$f" ] || [ ! -f "$SRC/vendor/.$DAISYUI_VERSION" ]; then
    curl -fsSL -o "$SRC/vendor/$f" "https://github.com/saadeghi/daisyui/releases/download/$DAISYUI_VERSION/$f"
  fi
done
touch "$SRC/vendor/.$DAISYUI_VERSION"

if [ "${1:-}" = "--watch" ]; then
  exec "$TW" -i "$SRC/app.css" -o "$OUT" --watch
fi
"$TW" -i "$SRC/app.css" -o "$OUT" --minify
