"""工具侧的「这次报哪个号」。

池里可能有多个号，每个号有自己的 guid / openid / appid，也可能有账号级 qimei36。
工具要报「设备三件套」时得先挑一个号。规则必须和运行期一致，否则拿工具输出
去对线上日志会对不上号。

规则（与 core/pool.py:current_id() 同一套，别在工具里各写一遍）：

1. 显式指定 ``account_id``（``--account N``）
2. ``config.json`` 的 ``active_account_id``（该号存在且 ``status='active'``）
   —— 手动模式下所有请求就是它，控制台「使用中」也是它
3. 回退：最小 id 的 ``active`` 号

返回 ``(row_dict | None, rule)``；``rule`` 写进工具输出，说明这次是按哪条挑的。
"""


def _fetch(conn, aid):
    row = conn.execute("SELECT * FROM accounts WHERE id=?", (int(aid),)).fetchone()
    return dict(row) if row is not None else None


def pick(conn, config=None, account_id=None):
    if account_id:
        row = _fetch(conn, account_id)
        if row is None:
            return None, "explicit-missing"
        return row, "explicit"

    want = 0
    try:
        want = int((config or {}).get("active_account_id") or 0)
    except (TypeError, ValueError):
        want = 0
    if want:
        row = _fetch(conn, want)
        if row is not None and str(row.get("status") or "") == "active":
            return row, "active-account-id"

    row = conn.execute(
        "SELECT * FROM accounts WHERE status='active' ORDER BY id LIMIT 1").fetchone()
    if row is None:
        return None, "none"
    return dict(row), "first-active"
