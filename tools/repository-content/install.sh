#!/bin/sh
set -eu
root=$(git rev-parse --show-toplevel)
if git config --get core.hooksPath >/dev/null; then
  echo 'This clone uses a custom hooks path. Add the repository content checks to its hooks.' >&2
  exit 1
fi
hooks=$(git rev-parse --path-format=absolute --git-path hooks)
mkdir -p "$hooks"
for hook in pre-commit commit-msg pre-push; do
  if [ -e "$hooks/$hook" ] || [ -L "$hooks/$hook" ]; then
    if ! grep -qx '# Terraform Works repository content hook' "$hooks/$hook"; then
      echo "Existing $hook hook needs manual integration. No hooks were replaced." >&2
      exit 1
    fi
  fi
done
test -f "$root/tools/repository-content/check.py"
environment="$(dirname "$hooks")/repository-content-venv"
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo 'Repository content hooks require Python 3.10 or later.' >&2
  exit 1
fi
python3 -m venv "$environment"
"$environment/bin/python" -m pip install --disable-pip-version-check -r "$root/tools/repository-content/requirements.txt"
for hook in pre-commit commit-msg pre-push; do
  case "$hook" in
    pre-commit) mode=index ;;
    commit-msg) mode=message ;;
    pre-push) mode=push ;;
  esac
  cat > "$hooks/$hook" <<EOF
#!/bin/sh
# Terraform Works repository content hook
set -eu
root=\$(git rev-parse --show-toplevel)
environment=\$(git rev-parse --path-format=absolute --git-common-dir)/repository-content-venv
if [ "$mode" = message ]; then
  exec "\$environment/bin/python" "\$root/tools/repository-content/check.py" "$mode" "\$1"
fi
exec "\$environment/bin/python" "\$root/tools/repository-content/check.py" "$mode"
EOF
  chmod +x "$hooks/$hook"
done
