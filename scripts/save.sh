#!/bin/bash
# Commit data/ and push it. -X ours: where another run changed the same lines, keep what is already on main
# (for example a ticket saved a moment ago).
set -e
if [ -z "$(git status --porcelain -- data)" ]; then echo "Không có gì mới."; exit 0; fi
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data
git commit -q -m "Cập nhật kết quả $(TZ=Asia/Ho_Chi_Minh date +%d/%m/%Y)"
for i in 1 2 3; do
  git pull --rebase -X ours -q origin main && git push -q && exit 0
  git rebase --abort 2>/dev/null || true
  sleep 5
done
exit 1
