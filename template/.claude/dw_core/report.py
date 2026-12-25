"""Offline, dependency-free review views. No SQL text or key samples."""

from __future__ import annotations

import html
from pathlib import Path

from .check import STATUS_LABEL
from .files import write_json, write_text

ACTIONS = {
    "lint-sql": "Run dw lint on the listed SQL and fix the reported lines.",
    "sql-target": "Match the manifest to the actual write target.",
    "contract-validate": "Check owner, business keys, column types and units.",
    "contract-diff": "Review the baseline and record the team's migration decision.",
    "ddl-vs-contract": "Align the declared types, nullability and partition columns.",
    "dqc-config": "Compare the config with dw dqc gen in a separate file.",
    "data-quality": "Review the export schema and flagged source lines.",
    "reconcile": "Check scope, source snapshots, units and tolerances before comparing again.",
    "changeset-scope": "Map the changed inputs to tables in the manifest.",
    "snapshot": "Rerun against stable inputs.",
    "inputs": "Restore the missing or invalid inputs.",
}


def blockers(record):
    return [item for item in record["items"] if item["status"] in ("fail", "unverified")]


def summary(data):
    lines = [
        f"dw run  {STATUS_LABEL[data['overall']]}  |  {data['mode']}  |  "
        f"{len(data['reports'])} target(s)  |  exit {data['exit_code']}"
    ]
    for report in data["reports"]:
        lines.append(
            f"  {STATUS_LABEL[report['overall']]:10} {report['table']}  "
            f"{report['environment']} / {report['partition']}"
        )
        for item in blockers(report):
            lines.append(f"    {item['name']}: {item['reason']}")
    return "\n".join(lines)


def _esc(text):
    return html.escape(str(text), quote=True)


def _md(text):
    return _esc(" ".join(str(text).splitlines())).replace("|", "&#124;").replace("`", "&#96;")


def _amount(value, unit):
    raw = str(value)
    if unit in ("yuan", "qian_yuan", "thousand", "million"):
        a, _, b = raw.partition(".")
        return f"{a}.{b.rstrip('0').ljust(2, '0')}"
    return raw


def _totals(record):
    for name, total in record.get("comparison", {}).get("totals", {}).items():
        unit = total.get("target_unit", "")
        values = [
            _amount(total.get(k + "_in_target_unit", "—"), unit) for k in ("left", "right", "delta")
        ]
        yield (name, unit, *values, total.get("differences", 0), total.get("null_mismatches", 0))


def markdown(data):
    lines = [
        f"# Warehouse review · {STATUS_LABEL[data['overall']]}",
        "",
        f"{data['mode']} · {data['generated_at']} · exit {data['exit_code']}",
        "",
        "| Table | Scope | Result | Needs attention |",
        "|---|---|---|---|",
    ]
    for r in data["reports"]:
        trouble = ", ".join(i["name"] for i in blockers(r)) or "—"
        lines.append(
            f"| {_md(r['table'])} | {_md(r['environment'])} / {_md(r['partition'])} "
            f"| **{STATUS_LABEL[r['overall']]}** | {trouble} |"
        )
    for r in data["reports"]:
        lines += ["", f"## {_md(r['table'])}", ""]
        for item in r["items"]:
            lines.append(
                f"- **{STATUS_LABEL[item['status']]}** · {item['name']} — {_md(item['reason'])}"
            )
        for name, unit, left, right, delta, diffs, nulls in _totals(r):
            lines.append(
                f"- **{_md(name)}** · {_md(left)} → {_md(right)} {_md(unit)} "
                f"· Δ {_md(delta)} · {_md(diffs)} differences · {_md(nulls)} NULL mismatches"
            )
        if r.get("impact"):
            lines += ["", "Downstream · " + ", ".join(_md(p["table"]) for p in r["impact"])]
    lines += ["", "Results cover the supplied inputs. They do not prove which job produced an export."]
    return "\n".join(lines) + "\n"


_STYLE = """
:root{font:15px/1.55 'Segoe UI','Microsoft YaHei',system-ui,sans-serif;color:#182a36;background:#f5f7f9}
*{box-sizing:border-box}body{margin:0}main,header>div{max-width:1080px;padding:28px;margin:auto}
header{background:#102736;color:#fff;border-top:5px solid #5bd5ba}header>div{padding-block:26px}
.top,.row,nav{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.top{font:600 12px 'Cascadia Mono',Consolas,monospace;letter-spacing:.1em;color:#95e0cd}
h1{font-size:clamp(24px,4vw,34px);margin:20px 0 6px;letter-spacing:-.032em}
p{margin:6px 0}header p{color:#c4d1d9}h2{font-size:18px;margin:20px 0 12px}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:18px}
.metrics div,details,.action{background:#fff;border:1px solid #dbe2e7;border-radius:10px}
.metrics div{padding:12px 18px;font-size:13px}.metrics b{display:block;font-size:31px;line-height:1.25}
.pass{color:#056851;background:#dcf7ed}.fail{color:#a22131;background:#ffe1e6}
.unverified{color:#8d4a02;background:#fff0cd}.not_applicable{color:#475569;background:#e9eef3}
.tag{font:700 12px 'Cascadia Mono',Consolas,monospace;padding:5px 9px;border-radius:5px;white-space:nowrap}
.action{padding:14px 18px;margin:8px 0;border-left:4px solid #d89536}.action p{overflow-wrap:anywhere}
small,footer,.muted{color:#526575;font-size:13px}details{margin:12px 0;overflow:hidden}
summary{cursor:pointer;padding:18px}summary:hover{background:#f5fafb}summary b{font-size:17px}
summary::marker{color:#597985}code,b,td{overflow-wrap:anywhere}code{font:13px 'Cascadia Mono',Consolas,monospace}
.inner{padding:0 18px 18px}table{width:100%;border-collapse:collapse;text-align:left}
td,th{padding:11px 8px;border-top:1px solid #e2e8ed;vertical-align:top;font-size:14px}
th{font-size:12px;color:#526575;background:#f7f9fb}td:first-child{width:150px}td:nth-child(2){width:116px}
nav{margin-top:24px}button,input{font:inherit;background:white;color:inherit;border:1px solid #c7d2da;
border-radius:7px;padding:7px 12px}button{cursor:pointer}button:hover{background:#dcf7ed}
footer{border-top:1px solid #d8e0e5;margin-top:28px;padding-top:16px}
.brand{display:flex;align-items:center;gap:10px;font-size:14px;letter-spacing:.06em}
h1{display:flex;align-items:center;gap:14px;flex-wrap:wrap}h1 .tag{font-size:14px;padding:6px 12px}
.action.fail-row{border-left-color:#d5465b}.action b{font-size:17px}
.money{display:grid;grid-template-columns:1.4fr repeat(4,1fr);gap:10px;align-items:center;
margin:14px 0;overflow-wrap:anywhere;background:#f3f7fa;border-radius:8px;padding:13px 16px}
.money small{display:block;font-size:12px}.money b{font-size:21px;display:block;line-height:1.55;
font-variant-numeric:tabular-nums}.money strong{font:600 15px Consolas,monospace}
.money .error{color:#b3233a}.money .good{color:#00664c}
.metrics .negative b{color:#b3233a}.metrics .warning b{color:#8d4a02}
@media(max-width:660px){main,header>div{padding:18px}.metrics{grid-template-columns:1fr 1fr;gap:8px}
th{display:none}td{display:block;border:0;padding:4px}tr{display:block;border-top:1px solid #dbe2e7;
padding:8px 0}input{width:100%}.money{grid-template-columns:1fr 1fr}.money div:first-child{grid-column:span 2}summary b{display:block}}
@media print{header{background:white;color:#182a36}header p,.top{color:#182a36}nav{display:none}
details{break-inside:avoid}details[hidden]{display:block}}
"""
_SCRIPT = """
const rows = Array.from(document.querySelectorAll('details'));
document.querySelector('input').addEventListener('input',e=>{
  const q=e.target.value.toLowerCase().trim();
  for(const r of rows)r.hidden=!r.textContent.toLowerCase().includes(q);
});
for(const b of document.querySelectorAll('button'))b.onclick=()=>{
  for(const r of rows)r.open=b.value==='all'||r.dataset.status!=='pass';
};
window.addEventListener('beforeprint',()=>{for(const r of rows)r.open=true});
"""


def _badge(value):
    return f'<span class="tag {value}">{STATUS_LABEL[value]}</span>'


def _totals_html(record):
    parts = []
    for name, unit, left, right, delta, diffs, nulls in _totals(record):
        label = {"yuan": "元 · yuan", "fen": "分 · fen", "cent": "cent", "qian_yuan": "千元"}.get(
            unit, unit
        )
        cells = [f"<div><small>指标 · Metric</small><strong>{_esc(name)}</strong> {_esc(label)}</div>"]
        for title, value in (
            ("参照 · Expected", left),
            ("目标 · Actual", right),
            ("差额 · Delta", delta),
        ):
            cls = "good" if title.endswith("Delta") and value in ("0", "0.00") else ""
            cells.append(f'<div><small>{title}</small><b class="{cls}">{_esc(value)}</b></div>')
        cls = "error" if diffs or nulls else ""
        cells.append(f'<div><small>数值差异 · Diffs</small><b class="{cls}">{_esc(diffs)}</b></div>')
        parts.append('<div class="money">' + "".join(cells) + "</div>")
    return "".join(parts)


def html_report(data):
    reports = data["reports"]
    pending = [(r, i) for r in reports for i in blockers(r)]
    items = [i for r in reports for i in r["items"]]
    metrics = [
        (len(reports), "目标 · Targets"),
        (len(items), "检查 · Checks"),
        (sum(i["status"] == "fail" for i in items), "失败 · Failed"),
        (sum(i["status"] == "unverified" for i in items), "待核实 · Unverified"),
    ]
    body = [
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>dw-harness · {STATUS_LABEL[data["overall"]]} · Warehouse review</title>
<style>{_STYLE}</style><header><div><div class="top"><span class="brand"><svg width="28" height="28" viewBox="0 0 32 32" fill="none" aria-hidden="true">
<path d="M2 10 16 3 30 10 16 17Z" fill="#5bd5ba"/><path d="M2 15 16 22 30 15M2 21 16 28 30 21" stroke="#7abfff" stroke-width="3"/></svg>
DW-HARNESS <span>v{_esc(data["tool_version"])}</span></span>
<span>{_esc(data["generated_at"])}</span></div>
<h1>数仓变更验收 {_badge(data["overall"])}</h1>
<p>Warehouse review &nbsp; / &nbsp; {_esc(data["mode"])} &nbsp; / &nbsp;
{("Verify only" if data["verify_only"] else "Fresh run")} &nbsp; / &nbsp;
{_esc((data.get("commit") or "workspace")[:12])} &nbsp; / &nbsp; exit {data["exit_code"]}</p>
</div></header><main><section class="metrics">"""
    ]
    for (n, label), cls in zip(metrics, ("", "", "negative", "warning")):
        body.append(f'<div class="{cls if n else ""}"><b>{n}</b>{label}</div>')
    body.append("</section>")
    if data["mode"] == "local":
        body.append(
            '<p class="muted">本地预览 · Local review only. Signed evidence is not required.</p>'
        )
    if pending:
        body.append("<h2>需要处理 · Next actions</h2>")
    for record, item in pending:
        info = _totals_html(record) if item["name"] == "reconcile" else ""
        body.append(f"""<div class="action {item["status"]}-row">{_badge(item["status"])} &nbsp;<b>{_esc(record["table"])}</b> ·
{_esc(item["name"])}<p>{_esc(item["reason"])}</p>{info}<small>{_esc(ACTIONS.get(item["name"], "Review inputs."))}</small></div>""")
    body.append("""<nav><input type="search" aria-label="查找" placeholder="查表名或规则 · Filter">
<div><button value="issues">只展开问题</button> <button value="all">展开全部</button></div></nav>""")
    for r in reports:
        opened = " open" if blockers(r) else ""
        body.append(f"""<details data-status="{r["overall"]}"{opened}><summary>
<b>{_esc(r["table"])}</b> &nbsp; {_badge(r["overall"])}
<small> &nbsp; {_esc(r["environment"])} / {_esc(r["partition"])}</small></summary><div class="inner">""")
        comparison = r.get("comparison", {})
        counts = comparison.get("counts", {})
        if "matched_keys" in counts:
            body.append(
                f"<p>匹配键 {_esc(counts['matched_keys'])} · 数值差异 {_esc(counts.get('differences', 0))} "
                f"· 空值差异 {_esc(counts.get('null_mismatches', 0))}</p>"
            )
        if not any(item["name"] == "reconcile" for item in blockers(r)):
            body.append(_totals_html(r))
        body.append(
            "<table><tr><th>检查 · Check</th><th>结果 · Result</th><th>依据 · Evidence</th></tr>"
        )
        for item in r["items"]:
            body.append(
                f"<tr><td><code>{_esc(item['name'])}</code></td><td>{_badge(item['status'])}</td>"
                f"<td>{_esc(item['reason'])}<br><small>{_esc(item['evidence'])}</small></td></tr>"
            )
        body.append("</table>")
        for name, lines in r.get("quality", {}).get("sample_lines", {}).items():
            if lines:
                body.append(f"<p>CSV · {_esc(name)} · 行 {_esc(', '.join(map(str, lines)))}</p>")
        for impact in r.get("impact", []):
            body.append(f"<p>下游 · <code>{_esc(' → '.join(impact['path']))}</code></p>")
        body.append("</div></details>")
    for note in data.get("lineage_notes", []):
        body.append(f"<p class='muted'>Lineage · {_esc(note)}</p>")
    body.append(
        "<footer>检查范围限于提供的文件与分区，导出数据与作业的对应关系需另外确认。"
        "<br>Input checks do not establish which job produced an export.</footer></main>"
        f"<script>{_SCRIPT}</script></html>"
    )
    return "".join(body)


def save_reports(data, folder: Path):
    # Publish the machine-readable snapshot last. It is the authoritative view.
    write_text(folder / "check_report.html", html_report(data))
    write_text(folder / "check_report.md", markdown(data))
    write_json(folder / "check_report.json", data)
