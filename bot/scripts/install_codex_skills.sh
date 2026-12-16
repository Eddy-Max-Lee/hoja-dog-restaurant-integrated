#!/usr/bin/env bash

set -euo pipefail

CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
SKILLS_DIR="$CODEX_HOME/skills"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/codex-skill-install.XXXXXX")"

cleanup() {
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing required command: $1" >&2
    exit 1
  fi
}

copy_skill_dir() {
  local src="$1"
  local dest_name="$2"
  local repo_url="$3"
  local commit_sha="$4"
  local dest="$SKILLS_DIR/$dest_name"

  rm -rf "$dest"
  mkdir -p "$dest"
  cp -a "$src"/. "$dest"/
  cat > "$dest/.installed-from.txt" <<EOF
repo=$repo_url
commit=$commit_sha
installed_at=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
EOF
  echo "Installed $dest_name"
}

install_repo() {
  local name="$1"
  local repo_url="$2"
  local mode="$3"
  local source_dir="$4"
  local prefix="${5:-}"

  local clone_dir="$WORK_DIR/$name"
  echo
  echo "==> Cloning $repo_url"
  git clone --depth 1 "$repo_url" "$clone_dir" >/dev/null 2>&1

  local commit_sha
  commit_sha="$(git -C "$clone_dir" rev-parse HEAD)"
  local source_path="$clone_dir/$source_dir"

  if [[ ! -d "$source_path" ]]; then
    echo "Source directory not found: $source_dir in $repo_url" >&2
    exit 1
  fi

  case "$mode" in
    single)
      copy_skill_dir "$source_path" "$prefix" "$repo_url" "$commit_sha"
      ;;
    bundle)
      local installed=0
      local skill_dir
      for skill_dir in "$source_path"/*; do
        [[ -d "$skill_dir" ]] || continue
        copy_skill_dir "$skill_dir" "${prefix}$(basename "$skill_dir")" "$repo_url" "$commit_sha"
        installed=$((installed + 1))
      done
      echo "Installed $installed skills from $name"
      ;;
    *)
      echo "Unknown mode: $mode" >&2
      exit 1
      ;;
  esac
}

verify_skill() {
  local dir_name="$1"
  local skill_path="$SKILLS_DIR/$dir_name"

  if [[ ! -f "$skill_path/SKILL.md" ]]; then
    echo "Verification failed: missing $skill_path/SKILL.md" >&2
    exit 1
  fi
}

require_cmd git
require_cmd cp
require_cmd find

mkdir -p "$SKILLS_DIR"

echo "Installing skills into $SKILLS_DIR"

install_repo \
  "superpowers" \
  "https://github.com/obra/superpowers" \
  "bundle" \
  "skills" \
  "superpowers__"

install_repo \
  "shadcn-ui" \
  "https://github.com/shadcn-ui/ui" \
  "single" \
  "skills/shadcn" \
  "shadcn"

install_repo \
  "owasp-security" \
  "https://github.com/agamm/claude-code-owasp" \
  "single" \
  ".claude/skills/owasp-security" \
  "owasp-security"

install_repo \
  "trailofbits" \
  "https://github.com/trailofbits/skills" \
  "bundle" \
  ".codex/skills" \
  "trailofbits__"

echo
echo "==> Verifying installed skills"
verify_skill "shadcn"
verify_skill "owasp-security"
verify_skill "superpowers__using-superpowers"
verify_skill "trailofbits__gh-cli"

echo
echo "Installed skill count:"
find "$SKILLS_DIR" -mindepth 1 -maxdepth 1 -type d | wc -l

echo
echo "Sample installed skills:"
find "$SKILLS_DIR" -mindepth 1 -maxdepth 1 -type d | sort | sed -n '1,20p'
