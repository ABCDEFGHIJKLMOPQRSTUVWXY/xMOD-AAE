# -*- coding: utf-8 -*-
"""从 P0_MIMO_POC.json 生成离线听测页（dist/studio-poc/listening.html）。

用法（仓库根目录）::

    .venv\\Scripts\\python.exe scripts\\studio\\make_listening_sheet.py
    .venv\\Scripts\\python.exe scripts\\studio\\make_listening_sheet.py --open

页面自包含（无外部 CDN），音频用相对路径 samples/<file>.wav；
评分存 localStorage，可导出 JSON（保存到 dist/studio-poc/listening_scores.json）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import webbrowser

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_JSON = os.path.join(_REPO_ROOT, "docs", "reports", "studio", "P0_MIMO_POC.json")
DEFAULT_OUT = os.path.join(_REPO_ROOT, "dist", "studio-poc", "listening.html")


def _sample(file: str, **extra) -> dict:
    item = {"file": file}
    item.update(extra)
    return item


def build_data(report: dict) -> dict:
    p1 = report.get("p1") or {}
    p2 = report.get("p2") or {}
    p3 = report.get("p3") or {}
    p4 = report.get("p4") or {}
    p5 = report.get("p5") or {}

    p1_groups = []
    for key, label in (("voicedesign", "文字设计（voicedesign）×5"), ("voiceclone", "克隆（voiceclone）×5")):
        sec = p1.get(key) or {}
        samples = []
        f0s = sec.get("f0_median_hz") or []
        for index, name in enumerate(sec.get("samples") or []):
            samples.append(
                _sample(
                    name,
                    f0=(f0s[index] if index < len(f0s) else None),
                    duration_ms=(sec.get("duration_ms") or [None] * 99)[index]
                    if index < len(sec.get("duration_ms") or [])
                    else None,
                )
            )
        p1_groups.append(
            {
                "key": key,
                "label": label,
                "samples": samples,
                "duration_cv": sec.get("duration_cv"),
                "f0_cv": sec.get("f0_cv"),
            }
        )

    p2_emotions = []
    for emotion, sec in (p2.get("emotions") or {}).items():
        p2_emotions.append(
            {
                "label": emotion,
                "samples": [_sample(name) for name in sec.get("samples") or []],
                "durations": sec.get("duration_ms") or [],
            }
        )

    p3_tags = []
    for tag, sec in (p3.get("tags") or {}).items():
        p3_tags.append(
            {
                "label": tag,
                "samples": [_sample(name) for name in sec.get("samples") or []],
                "ratios": sec.get("duration_ratio_vs_baseline") or [],
            }
        )

    p4_rates = []
    for rate, sec in (p4.get("rates") or {}).items():
        runs = sec.get("runs") or []
        p4_rates.append(
            {
                "rate": rate,
                "target": sec.get("target_duration_ratio"),
                "samples": [
                    _sample(
                        run.get("sample"),
                        duration_ms=run.get("duration_ms"),
                        ratio=run.get("duration_ratio_vs_base"),
                    )
                    for run in runs
                    if run.get("sample")
                ],
                "atempo": sec.get("atempo"),
                "mean_ratio": sec.get("duration_ratio_mean"),
            }
        )

    p5_variants = []
    for variant in p5.get("variants") or []:
        p5_variants.append(
            {
                "file": variant.get("sample"),
                "pitch_st": variant.get("pitch_st"),
                "formant": variant.get("formant"),
                "duration_delta_ms": variant.get("duration_delta_ms"),
                "f0_error": variant.get("f0_ratio_relative_error"),
            }
        )

    return {
        "p1": {
            "description": p1.get("description"),
            "text": p1.get("text"),
            "groups": p1_groups,
            "sample_meta": p1.get("voiceclone_sample") or {},
        },
        "p2": {"text": p2.get("text"), "emotions": p2_emotions},
        "p3": {
            "text": p3.get("text"),
            "baseline": (p3.get("baseline") or {}).get("sample"),
            "tags": p3_tags,
        },
        "p4": {
            "text": p4.get("text"),
            "base_duration_ms": p4.get("base_duration_ms"),
            "rates": p4_rates,
        },
        "p5": {
            "text": p5.get("text"),
            "base": (p5.get("base") or {}).get("sample"),
            "variants": p5_variants,
        },
    }


_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>xMOD-AAE Studio P0 听测</title>
<style>
  :root { color-scheme: dark; --bg:#0f1115; --card:#171b22; --line:#2a303b; --text:#e6e9ef; --muted:#9aa4b2; --accent:#6ea8fe; --warn:#f2b84b; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif; background: var(--bg); color: var(--text); }
  header { position: sticky; top: 0; z-index: 9; background: rgba(15,17,21,.96); border-bottom: 1px solid var(--line); padding: 12px 22px; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; }
  header h1 { font-size: 17px; margin: 0; }
  header .bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  main { max-width: 1100px; margin: 0 auto; padding: 18px 20px 80px; }
  section.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 16px 18px; margin: 16px 0; }
  h2 { font-size: 16px; margin: 0 0 8px; }
  h3 { font-size: 14px; margin: 16px 0 8px; color: #cfd6e2; }
  p.note { color: var(--muted); font-size: 12.5px; line-height: 1.65; margin: 6px 0; }
  .samples { display: grid; gap: 6px; margin: 6px 0 10px; }
  .sample { display: grid; grid-template-columns: 170px 1fr auto; gap: 10px; align-items: center; font-size: 12.5px; }
  .sample code { color: #b9c3d3; font-size: 12px; }
  .sample .meta { color: var(--muted); font-size: 11.5px; white-space: nowrap; }
  audio { height: 32px; width: 100%; max-width: 420px; }
  .field { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 6px 0; font-size: 13px; }
  .field label { color: #cfd6e2; }
  select, input[type="text"], textarea { background: #0f131a; color: var(--text); border: 1px solid #333b48; border-radius: 6px; padding: 5px 8px; font-size: 13px; font-family: inherit; }
  textarea { width: 100%; min-height: 54px; resize: vertical; }
  .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 10px 18px; }
  button { background: #223047; color: #e6e9ef; border: 1px solid #3a4b68; border-radius: 6px; padding: 6px 12px; cursor: pointer; font-size: 13px; }
  button:hover { background: #2c3f5c; }
  button.primary { background: #2f5fa7; border-color: #4a7ec9; }
  .pill { font-size: 12px; border: 1px solid var(--line); border-radius: 999px; padding: 3px 10px; color: var(--muted); }
  .export { display: none; margin-top: 10px; }
  .export textarea { min-height: 140px; font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
  .warn { color: var(--warn); }
  .badge { display: inline-block; font-size: 11px; padding: 1px 7px; border-radius: 999px; background: #243040; color: #b9c3d3; margin-left: 6px; }
  .group { border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; margin: 10px 0; }
</style>
</head>
<body>
<header>
  <h1>xMOD-AAE Studio · P0 MiMo 听测</h1>
  <div class="bar">
    <span class="pill">已填 <b id="answered">0</b> / <b id="total">0</b></span>
    <button id="export-btn" class="primary" type="button">生成结果 JSON</button>
    <button id="copy-btn" type="button">复制 JSON</button>
  </div>
</header>
<main>
  <section class="card">
    <h2>开始之前</h2>
    <p class="note">
      用耳机或音箱按顺序听；1–5 分（1=差/完全不可辨，5=好/完全可辨），每题都可不答后补。
      评分自动保存在本浏览器 localStorage；听完点右上角「生成结果 JSON」，把文件保存到
      <code>D:\Github\xMOD-AAE\dist\studio-poc\listening_scores.json</code>（或把 JSON 粘贴发给小默，由它回填报告）。
      本页离线可用，音频来自同目录 <code>samples/</code>。
    </p>
    <div class="field"><label>听测人（可选，写入报告）</label><input id="tester" type="text" size="16" placeholder="管理员"></div>
  </section>
  <div id="app"></div>
  <section class="card">
    <h2>补充意见</h2>
    <div class="field"><label>其他备注 / 想调整的默认值</label></div>
    <textarea data-score="overall.notes" placeholder="例如：+4 半音有点电音；希望默认语速 1.0；标签（苦笑）听不出……"></textarea>
  </section>
  <section class="card export" id="export-card">
    <h2>结果 JSON（请复制保存）</h2>
    <p class="note">保存为 <code>dist/studio-poc/listening_scores.json</code>，或直接粘贴给小默。</p>
    <textarea id="export-json" readonly></textarea>
  </section>
</main>
<script>
const DATA = __DATA_JSON__;

const STORAGE_KEY = 'xmod-studio-p0-listening-v1';
const state = loadState();

function loadState() {
  try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}') || {}; }
  catch (e) { return {}; }
}
function saveState() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) {}
}
function el(tag, attrs, children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else node.setAttribute(key, value);
    }
  }
  for (const child of (children || [])) {
    if (child === null || child === undefined) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}
function sampleRow(sample, extra) {
  const meta = [];
  if (sample.duration_ms) meta.push(`${Math.round(sample.duration_ms)}ms`);
  if (sample.f0) meta.push(`F0 ${Math.round(sample.f0)}Hz`);
  if (sample.ratio) meta.push(`时长比 ${sample.ratio}`);
  if (extra) meta.push(extra);
  return el('div', { class: 'sample' }, [
    el('code', { text: sample.file }),
    el('audio', { controls: '', preload: 'none', src: 'samples/' + sample.file }),
    el('span', { class: 'meta', text: meta.join(' · ') }),
  ]);
}
function scoreSelect(field, options, label) {
  const select = el('select', { 'data-score': field, 'data-label': label });
  select.appendChild(el('option', { value: '', text: '未选' }));
  for (const [value, text] of options) select.appendChild(el('option', { value: String(value), text }));
  select.value = state[field] || '';
  select.addEventListener('change', () => { state[field] = select.value; saveState(); updateProgress(); });
  return select;
}
function scoreText(field, placeholder) {
  const input = el('input', { type: 'text', 'data-score': field, placeholder: placeholder || '' });
  input.value = state[field] || '';
  input.addEventListener('input', () => { state[field] = input.value; saveState(); });
  return input;
}
function field(label, control) {
  return el('div', { class: 'field' }, [el('label', { text: label }), control]);
}
function scale(field, label) {
  return field(label, scoreSelect(field, [
    ['1', '1 很差'], ['2', '2 较差'], ['3', '3 一般'], ['4', '4 较好'], ['5', '5 很好'],
  ], label));
}
function note(text) { return el('p', { class: 'note', text }); }
function group(title, nodes) {
  return el('div', { class: 'group' }, [el('h3', { text: title }), ...nodes]);
}

function buildP1() {
  const section = el('section', { class: 'card' }, [
    el('h2', { text: 'P1 角色音色：voicedesign ×5 vs voiceclone ×5' }),
    note(`固定描述：${DATA.p1.description || ''}`),
    note(`固定文本：${DATA.p1.text || ''}`),
  ]);
  for (const grp of DATA.p1.groups) {
    const nodes = [
      note(`时长 CV ${(grp.duration_cv * 100).toFixed(1)}% · F0 CV ${(grp.f0_cv * 100).toFixed(1)}%（F0 漂移是客观提示，最终以耳朵为准）`),
      el('div', { class: 'samples' }, grp.samples.map((s) => sampleRow(s))),
      scale(`p1.${grp.key}.same_person`, '这 5 次像同一个人吗？(1–5)'),
    ];
    section.appendChild(group(grp.label, nodes));
  }
  section.appendChild(field('哪组更稳定/更像同一人？', scoreSelect('p1.preferred', [
    ['voicedesign', 'voicedesign 更稳'], ['voiceclone', 'voiceclone 更稳'], ['tie', '差不多'], ['neither', '两组都明显漂移'],
  ], 'preferred')));
  section.appendChild(field('备注（例如哪几次不像同一人）', scoreText('p1.notes')));
  return section;
}

function buildP2() {
  const section = el('section', { class: 'card' }, [
    el('h2', { text: 'P2 情绪可感：5 情绪 ×3 次（预设音色 冰糖）' }),
    note(`文本：${DATA.p2.text || ''}（风格标签 + 指令「用{标签}的语气说话。」）`),
  ]);
  for (const emo of DATA.p2.emotions) {
    const nodes = [
      el('div', { class: 'samples' }, emo.samples.map((s) => sampleRow(s))),
      el('div', { class: 'grid2' }, [
        scale(`p2.${emo.label}.distinct`, '能听出这种情绪吗？(1–5)'),
        scale(`p2.${emo.label}.stability`, '同情绪 3 次一致吗？(1–5)'),
      ]),
    ];
    section.appendChild(group(`${emo.label}（${emo.samples.length} 次）`, nodes));
  }
  section.appendChild(el('div', { class: 'grid2' }, [
    field('5 种情绪里能明确分辨出的数量', scoreSelect('p2.distinguishable_count', [
      ['0', '0'], ['1', '1'], ['2', '2'], ['3', '3'], ['4', '4'], ['5', '5（目标 ≥4）'],
    ], 'distinguishable_count')),
    field('整体音色是否漂移（变人/变腔调）？', scoreSelect('p2.timbre_drift', [
      ['no', '没有'], ['slight', '轻微'], ['obvious', '明显'],
    ], 'timbre_drift')),
  ]));
  section.appendChild(field('备注', scoreText('p2.notes')));
  return section;
}

function buildP3() {
  const section = el('section', { class: 'card' }, [
    el('h2', { text: 'P3 行内标签：5 标签 ×3 次 + 中性基线' }),
    note(`文本：${DATA.p3.text || ''}。标签放在行首（at=0）；先听基线，再听各标签。`),
  ]);
  if (DATA.p3.baseline) {
    section.appendChild(group('基线（无标签）', [
      el('div', { class: 'samples' }, [sampleRow({ file: DATA.p3.baseline })]),
    ]));
  }
  for (const tag of DATA.p3.tags) {
    const nodes = [
      el('div', { class: 'samples' }, tag.samples.map((s, i) => sampleRow(s, tag.ratios && tag.ratios[i] ? `基线比 ${tag.ratios[i]}` : null))),
      el('div', { class: 'grid2' }, [
        scale(`p3.${tag.label}.audible`, '能听到标签对应的效果吗？(1–5)'),
        field('标签文字被念出来了吗？', scoreSelect(`p3.${tag.label}.spoken`, [
          ['no', '没有念出（正确）'], ['yes', '被念出来了'], ['unsure', '不确定'],
        ], 'spoken')),
      ]),
    ];
    section.appendChild(group(tag.label, nodes));
  }
  section.appendChild(field('无效 / 建议剔除的标签或其他观察', scoreText('p3.notes')));
  return section;
}

function buildP4() {
  const section = el('section', { class: 'card' }, [
    el('h2', { text: 'P4 语速：MiMo 指令 vs 本地 atempo' }),
    note(`文本：${DATA.p4.text || ''}。rate 0.8 = 更慢（目标时长比 1.25）；rate 1.25 = 更快（目标 0.8）。先听同一 rate 的 3 次指令合成，再听本地 atempo 结果。`),
  ]);
  for (const entry of DATA.p4.rates) {
    if (entry.rate === '1.0') {
      const nodes = [
        note('rate=1.0（无指令）：用于感受同一请求的天然漂移（3 次时长可能不同）。'),
        el('div', { class: 'samples' }, entry.samples.map((s) => sampleRow(s))),
      ];
      section.appendChild(group('rate 1.0（参考）', nodes));
      continue;
    }
    const nodes = [
      note(`指令合成均值时长比 ${entry.mean_ratio}（目标 ${entry.target}）`),
      el('div', { class: 'samples' }, entry.samples.map((s) => sampleRow(s))),
      scale(`p4.${entry.rate}.instruction_naturalness`, '指令变速的自然度 (1–5)'),
    ];
    if (entry.atempo) {
      nodes.push(note('本地 atempo 结果（由 rate=1.0 的第一条 4320ms 变速，时长精确到目标）'));
      nodes.push(el('div', { class: 'samples' }, [sampleRow({
        file: entry.atempo.sample, duration_ms: entry.atempo.duration_ms, ratio: entry.atempo.duration_ratio_vs_base,
      })]));
      nodes.push(scale(`p4.${entry.rate}.atempo_naturalness`, 'atempo 变速的自然度 (1–5)'));
      nodes.push(field('这个 rate 下哪组更自然？', scoreSelect(`p4.${entry.rate}.preferred`, [
        ['instruction', 'MiMo 指令更自然'], ['atempo', '本地 atempo 更自然'], ['tie', '差不多'],
      ], 'preferred')));
    }
    section.appendChild(group(`rate ${entry.rate}`, nodes));
  }
  section.appendChild(field('备注（吞字/空洞/电音等）', scoreText('p4.notes')));
  return section;
}

function buildP5() {
  const section = el('section', { class: 'card' }, [
    el('h2', { text: 'P5 半音偏移：±2 / ±4 半音，preserved vs shifted' }),
    note(`文本：${DATA.p5.text || ''}。每个变体对照基线听；F0 与时长误差为客观测量，自然度请你判断。`),
  ]);
  if (DATA.p5.base) {
    section.appendChild(group('基线（0 半音）', [
      el('div', { class: 'samples' }, [sampleRow({ file: DATA.p5.base })]),
    ]));
  }
  const byStep = {};
  for (const v of DATA.p5.variants) {
    (byStep[v.pitch_st] = byStep[v.pitch_st] || []).push(v);
  }
  const steps = Object.keys(byStep).map(Number).sort((a, b) => a - b);
  for (const step of steps) {
    const nodes = [];
    for (const v of byStep[step]) {
      const label = v.formant === 'preserved' ? 'preserved（保共振峰）' : 'shifted（共振峰随动）';
      nodes.push(el('div', { class: 'samples' }, [sampleRow(
        { file: v.file, duration_delta_ms: v.duration_delta_ms },
        `时长变化 ${v.duration_delta_ms}ms · F0 误差 ${(v.f0_error * 100).toFixed(2)}%`
      )]));
      nodes.push(scale(`p5.${step}.${v.formant}.naturalness`, `${label} 自然度 (1–5)`));
    }
    section.appendChild(group(`${step > 0 ? '+' : ''}${step} 半音`, nodes));
  }
  section.appendChild(el('div', { class: 'grid2' }, [
    field('哪种 formant 更自然？', scoreSelect('p5.formant_preferred', [
      ['preserved', 'preserved 更自然'], ['shifted', 'shifted 更自然'], ['tie', '差不多'], ['both_bad', '都明显失真'],
    ], 'formant_preferred')),
    field('±4 半音可以接受吗？', scoreSelect('p5.accept_pm4', [
      ['yes', '可接受'], ['only_2', '只有 ±2 可接受'], ['no', '不可接受'],
    ], 'accept_pm4')),
    field('UI 半音范围是否保留 ±6？', scoreSelect('p5.keep_pm6', [
      ['keep', '保留 ±6（>±4 提示已有）'], ['shrink', '缩小到 ±4'], ['unsure', '不确定'],
    ], 'keep_pm6')),
  ]));
  section.appendChild(field('备注（哪一档开始明显失真）', scoreText('p5.notes')));
  return section;
}

function updateProgress() {
  const fields = Array.from(document.querySelectorAll('[data-score]')).filter((node) => !node.closest('#export-card'));
  const answered = fields.filter((node) => String(state[node.getAttribute('data-score')] || '').trim() !== '').length;
  document.getElementById('answered').textContent = String(answered);
  document.getElementById('total').textContent = String(fields.length);
}

function init() {
  const app = document.getElementById('app');
  app.appendChild(buildP1());
  app.appendChild(buildP2());
  app.appendChild(buildP3());
  app.appendChild(buildP4());
  app.appendChild(buildP5());
  // 恢复备注 / tester
  for (const node of document.querySelectorAll('[data-score]')) {
    const key = node.getAttribute('data-score');
    if (state[key] !== undefined && node.tagName === 'TEXTAREA') node.value = state[key];
    node.addEventListener('input', () => { state[key] = node.value; saveState(); });
  }
  const tester = document.getElementById('tester');
  tester.value = state['meta.tester'] || '';
  tester.addEventListener('input', () => { state['meta.tester'] = tester.value; saveState(); });
  document.getElementById('export-btn').addEventListener('click', exportJson);
  document.getElementById('copy-btn').addEventListener('click', copyJson);
  updateProgress();
}

function buildPayload() {
  const fields = {};
  for (const [key, value] of Object.entries(state)) {
    if (key.startsWith('meta.') || key === 'meta.tester') continue;
    if (value !== undefined && String(value).trim() !== '') fields[key] = value;
  }
  const payload = {
    schema: 'xmod-studio-p0-listening-v1',
    exported_at: new Date().toISOString(),
    tester: (state['meta.tester'] || '').trim(),
    fields,
  };
  return JSON.stringify(payload, null, 2);
}

function exportJson() {
  const text = buildPayload();
  const card = document.getElementById('export-card');
  const area = document.getElementById('export-json');
  card.style.display = 'block';
  area.value = text;
  area.focus();
  area.select();
  try {
    const blob = new Blob([text], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = el('a', { href: url, download: 'listening_scores.json' });
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  } catch (e) {}
}

async function copyJson() {
  const text = buildPayload();
  const card = document.getElementById('export-card');
  const area = document.getElementById('export-json');
  card.style.display = 'block';
  area.value = text;
  try {
    await navigator.clipboard.writeText(text);
    document.getElementById('copy-btn').textContent = '已复制 ✓';
    setTimeout(() => { document.getElementById('copy-btn').textContent = '复制 JSON'; }, 1500);
  } catch (e) {
    area.focus(); area.select();
    try { document.execCommand('copy'); } catch (err) {}
  }
}

init();
</script>
</body>
</html>
"""


def build_html(report: dict) -> str:
    data = build_data(report)
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return _HTML.replace("__DATA_JSON__", payload)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 P0 MiMo 听测页")
    parser.add_argument("--json", default=DEFAULT_JSON)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    args = parser.parse_args()
    with open(args.json, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    page = build_html(report)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(page)
    print(f"written {args.out} ({len(page)} chars)")
    if args.open:
        webbrowser.open("file:///" + os.path.abspath(args.out).replace("\\", "/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
