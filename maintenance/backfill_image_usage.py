# -*- coding: utf-8 -*-
"""把「生图用量入库」上线之前提交的生图任务补记进 usage 表。

## 为什么需要它

`core/tasks.py` 从 2026-11-29 11:10 起才在提交生图时写一条 `usage(kind='image')`。
在那之前的生图只写在 `tasks` 表里，控制台「最近请求」里看不到，所以用户会觉得
「今天生了一堆图，列表里只有一条」。

## 补什么、不补什么

- **补**：`tasks` 里有、`usage` 里没有对应行的生图任务。按 `updated_at` 落
  `at/iso`，按 `state` 落 `status`（completed→200、failed→502），
  `ms = updated_at - created_at`，`slot = 尺寸x尺寸`。
- **不补点数**：上游生图不回 token，点位只能用钱包差值量，而钱包只给「当前已用」，
  没法回溯到某一张图。所以补记行的 `points` 留 NULL，`detail` 里写明
  「历史补记：改造前提交，点数未记录」，页面显示「未记录」而不是「待入账」
  （后者会让人以为过一会儿会自动回填）。

`usage` 没有 task_id 列，靠 detail 开头的 `[img_xxxx]` 标记去重：新链路写的行也带
这个标记（`core/tasks.py` 的 `_log_image`），所以脚本可以反复跑。

## 用法

    python3 maintenance/backfill_image_usage.py              # 最近 72 小时
    python3 maintenance/backfill_image_usage.py --hours 0    # 全部历史
    python3 maintenance/backfill_image_usage.py --dry-run    # 只统计不写入
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.store import Store, iso  # noqa: E402

STATE_STATUS = {"completed": 200, "failed": 502}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=72, help="只补这么多小时内的任务；0 = 全部")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "data", "marvis.db"))
    a = ap.parse_args()

    st = Store(a.db)
    cut = 0 if a.hours <= 0 else time.time() - a.hours * 3600
    rows = st.q(
        "SELECT id, created_at, updated_at, model, size, prompt, state, account_id "
        "FROM tasks WHERE created_at >= ? AND model LIKE 'marvis-image%' "
        "ORDER BY created_at", (cut,))

    # 去重两路：① detail 里的 [task_id] 标记（新链路的行都有）；
    # ② 老行没有标记，用「时间相近 + 尺寸相同」兜住（11:10 那条测试行就是这种）
    have = set()
    loose = []
    for r in st.q("SELECT at, slot, detail FROM usage WHERE kind='image'"):
        d = (r["detail"] or "")
        if d.startswith("[") and "]" in d:
            have.add(d[1:d.find("]")])
        else:
            loose.append((float(r["at"] or 0), r["slot"] or ""))

    added = skipped = 0
    for r in rows:
        tid = r["id"]
        created = float(r["created_at"] or 0)
        if tid in have:
            skipped += 1
            continue
        try:
            slot = "%dx%d" % (int(r["size"] or 1024), int(r["size"] or 1024))
        except (TypeError, ValueError):
            slot = ""
        if any(abs(t - created) <= 120 and sl == slot for t, sl in loose):
            skipped += 1
            continue
        status = STATE_STATUS.get(r["state"])
        if status is None:          # submitted / working：没有结论，不补
            skipped += 1
            continue
        try:
            size = int(r["size"] or 1024)
        except (TypeError, ValueError):
            size = 1024
        prompt = (r["prompt"] or "").strip().replace("\n", " ")
        if len(prompt) > 50:
            prompt = prompt[:50] + "…"
        created = float(r["created_at"] or 0)
        updated = float(r["updated_at"] or created)
        ms = int(max(0, updated - created) * 1000)
        detail = "[%s] 历史补记：改造前提交，点数未记录 · %s" % (tid, prompt)
        if a.dry_run:
            print("would add", tid, r["state"], ms, "ms")
            added += 1
            continue
        st.x(
            "INSERT INTO usage(at,iso,model,slot,account_id,prompt_tokens,"
            "completion_tokens,total_tokens,ms,stream,status,kind,detail)"
            " VALUES(?,?,?,?,?,0,0,0,?,0,?,'image',?)",
            (created, iso(created), r["model"] or "marvis-image", "%dx%d" % (size, size),
             r["account_id"], ms, status, detail))
        added += 1

    print("任务 %d 条，补记 %d 条，跳过 %d 条（已有或未结）%s"
          % (len(rows), added, skipped, " · dry-run 未写入" if a.dry_run else ""))


if __name__ == "__main__":
    main()
