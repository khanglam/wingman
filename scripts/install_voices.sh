#!/bin/bash
# Kokoro v1.0 local English speech. Keep weights outside the app bundle.
set -euo pipefail
folder="$HOME/.wingman/voices"
base="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
mkdir -p "$folder"
cd "$folder"
temp="$(mktemp -d .install.XXXXXXXX)"
trap 'rm -rf "$temp"' EXIT
install_voice_file() {
    local file="$1" checksum="$2"
    if [[ -f "$file" ]] && printf '%s  %s\n' "$checksum" "$file" | shasum -a 256 -c -; then
        return
    fi
    curl --fail --location --retry 2 --output "$temp/$file" "$base/$file"
    printf '%s  %s\n' "$checksum" "$temp/$file" | shasum -a 256 -c -
    mv "$temp/$file" "$file"
}
install_voice_file kokoro-v1.0.onnx 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5
install_voice_file voices-v1.0.bin bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
