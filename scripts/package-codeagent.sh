#!/usr/bin/env bash
# Build on Linux x86_64 with CPython 3.12, Node.js 22 and the pinned upstream checkout.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
python -c 'import platform, sys
if sys.version_info[:2] != (3, 12) or platform.machine() != "x86_64" or sys.platform != "linux":
    raise SystemExit("Packaging requires Linux x86_64 and Python 3.12")'
mkdir -p work/releases
stage="$(mktemp -d work/package.XXXXXXXX)"
bundle="$stage/sec-agent-codeagent"
app="$bundle/app"
mkdir -p "$app"/{backend,knowledge,scripts,frontend,work/upstream/skills} "$bundle/cli/ca_bridge"
cp deploy/codeagent/{run.sh,README.md} "$bundle/"
cp deploy/codeagent/launcher.py "$app/"
cp ca_bridge/{__init__,cli,server}.py "$bundle/cli/ca_bridge/"
cp backend/{__init__,agent,archive,codeagent,contracts,dashboard,main,review,skill,standards,standards_review}.py "$app/backend/"
cp knowledge/controls.json "$app/knowledge/"
cp -R knowledge/sn0w1e "$app/knowledge/"
cp scripts/standards.cjs scripts/skill.lock "$app/scripts/"
cp work/upstream/LICENSE "$app/work/upstream/"
cp -R work/upstream/skills/security-audit "$app/work/upstream/skills/"
VITE_CODEAGENT_BUNDLE='' npm --prefix frontend run build
cp -R frontend/dist "$app/frontend/"
options=()
if [[ -n ${CA_WHEELS:-} ]]; then
    options=(--no-index --find-links "$CA_WHEELS")
fi
python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: \
    --no-compile --target "$app/deps" "${options[@]}" -r backend/requirements.txt
git describe --always --dirty > "$bundle/revision.txt"
(
    cd "$bundle"
    find . -type f ! -name SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS
    chmod -R a+rX app cli
    chmod 755 run.sh
)
archive="work/releases/sec-agent-codeagent-$(head -1 "$bundle/revision.txt").tar.gz"
tar -C "$stage" --owner=0 --group=0 -czf "$archive" sec-agent-codeagent
sha256sum "$archive"
