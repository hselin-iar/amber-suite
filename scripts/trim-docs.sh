#!/usr/bin/env bash
# Trim a local working copy: delete the docs and directory rule files that belong to other tracks.
# Run from the repo root (and again inside every new git worktree). The deletions are hidden from git
# (skip-worktree) and must never be committed. List source: docs/DOC4/DOC4.md section 4.7.
set -euo pipefail
who="${1:-}"
case "$who" in
  nilesh)
    files=(
      "docs/DOC2-specialists/DOC2-bid_leveling.md"
      "docs/DOC2-specialists/DOC2-lead_time_prediction.md"
      "docs/DOC2-specialists/DOC2-product_discovery.md"
      "docs/DOC2-specialists/DOC2-schedule_delivery_risk.md"
      "docs/DOC2-specialists/DOC2-spec_submittal_compliance.md"
      "docs/DOC2-specialists/DOC2-vendor_prequalification.md"
      "docs/DOC2-specialists/DOC2-vendor_subcontractor_discovery.md"
    ) ;;
  yash)
    files=(
      "docs/DOC2-specialists/DOC2-lead_time_prediction.md"
      "docs/DOC2-specialists/DOC2-private_deployment.md"
      "docs/DOC2-specialists/DOC2-product_discovery.md"
      "docs/DOC2-specialists/DOC2-reviewer_challenger.md"
      "docs/DOC2-specialists/DOC2-vendor_prequalification.md"
      "docs/DOC2-specialists/DOC2-vendor_subcontractor_discovery.md"
      "docs/DOC4/DOC4-trackC.md"
      "src/amber/core/fetch/AGENTS.md"
      "src/amber/core/fetch/CLAUDE.md"
      "src/amber/specialists/lead_time/AGENTS.md"
      "src/amber/specialists/lead_time/CLAUDE.md"
      "src/amber/specialists/product_discovery/AGENTS.md"
      "src/amber/specialists/product_discovery/CLAUDE.md"
      "src/amber/specialists/vendor_discovery/AGENTS.md"
      "src/amber/specialists/vendor_discovery/CLAUDE.md"
      "src/amber/specialists/prequal/AGENTS.md"
      "src/amber/specialists/prequal/CLAUDE.md"
    ) ;;
  arya)
    files=(
      "docs/DOC2-specialists/DOC2-bid_leveling.md"
      "docs/DOC2-specialists/DOC2-private_deployment.md"
      "docs/DOC2-specialists/DOC2-reviewer_challenger.md"
      "docs/DOC2-specialists/DOC2-schedule_delivery_risk.md"
      "docs/DOC2-specialists/DOC2-spec_submittal_compliance.md"
      "docs/DOC3-specialists/DOC3-schedule_delivery_risk.md"
      "docs/DOC3-specialists/DOC3-reviewer_challenger.md"
      "docs/DOC4/DOC4-trackA.md"
      "docs/DOC4/DOC4-trackB.md"
      "src/amber/deployment/AGENTS.md"
      "src/amber/deployment/CLAUDE.md"
      "src/amber/specialists/bid_leveling/AGENTS.md"
      "src/amber/specialists/bid_leveling/CLAUDE.md"
      "src/amber/specialists/compliance/AGENTS.md"
      "src/amber/specialists/compliance/CLAUDE.md"
      "src/amber/specialists/schedule_risk/AGENTS.md"
      "src/amber/specialists/schedule_risk/CLAUDE.md"
      "src/amber/specialists/reviewer/AGENTS.md"
      "src/amber/specialists/reviewer/CLAUDE.md"
    ) ;;
  *) echo "usage: scripts/trim-docs.sh nilesh|yash|arya" >&2; exit 2 ;;
esac
cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
n=0
for f in "${files[@]}"; do
  [ -e "$f" ] || continue
  if git ls-files --error-unmatch -- "$f" >/dev/null 2>&1; then git update-index --skip-worktree -- "$f"; fi
  rm -f -- "$f"; n=$((n+1))
done
echo "trimmed $n files for $who (local only; do not commit them)"
