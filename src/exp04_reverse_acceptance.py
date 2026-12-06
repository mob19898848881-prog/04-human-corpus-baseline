#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
L3-EXP-04 · 真人语料反向验收：筛子对人类作品的误判率全量实测
============================================================

为什么做这个实验
------------------------------------------------------------------
本机写作系统的筛子（R01–R17）是**质量闸门**。闸门的正确性判据不能是
「能拦住多少坏稿」——那只需要把阈值调极端。正确性判据必须是：

    **真人作品能过闸。**

这条判据来自本机铁律 13（2026-12-05 实测得出）：
「判据必须用人类语料做反向验收。把真人网文原文直接送筛子，
通过率是判据正确性的硬指标。旧配方表让 41.2% 的真人作品判红。」

但——那次测量只有 13 部 / 34 章，且是临时抽样。
**引用自己的旧数字不等于验证。** 本实验做全量实测。

本实验做什么
------------------------------------------------------------------
把 D:/novels（161 部真人网文）与起点精选合集（105 部）中的**真实章节**
逐章送入本机筛子，测量：

  1. 整体通过率（真人作品被放行的比例）——判据正确性的核心指标
  2. 各规则的命中率分布（哪条规则在误伤人类）
  3. 文体指标分布（均句长 / 短句率 / 对白占比）的真实人类分位
     —— 用于标定阈值，且与本机正文做对照
  4. 与「旧配方表」和「现配方表」的对照（若能复现）
  5. 人类作品在本机正文上的分布偏移（说明本机是否在向人类靠拢）

**关键防自证设计**：
  · 语料是**从未参与阈值标定的独立来源**（起点精选合集 / D:/novels
    部分书不在 2026-12-05 的 13 部样本内）
  · 阈值来自 config/*.json（代码里的真实值，不是本实验选的）
  · 章节切分规则在本实验内固定并公开
  · 所有中间产物落盘 JSON，可被第三方重算

**诚实边界**：
  · 「真人作品应 100% 过闸」并非绝对真理——某些规则（如空标点）
    人类作品也会犯。但**风格类规则**（均句长/短句率/对白占比）
    误伤人类作品即判据错误，这是硬指标。
  · 本实验测的是**当前配置**下的表现，不是所有可能配置。

用法：
    python labs/exp04_human_corpus_reverse_acceptance.py --sample 3
    python labs/exp04_human_corpus_reverse_acceptance.py --sample 5 --json results/exp04.json
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 本机筛子与配置（只读，不修改本机任何文件）。
#
# 【可移植性】本脚本依赖本机的写作系统筛子（sieve / creative_kit），
# 而该依赖不在本仓库内（属另一套工程，且语料同样不随仓库分发）。
# 因此这里**不在 import 期加载**——否则在 Linux / CI 上必然
# ModuleNotFoundError: No module named 'core'，让 CI 因无关原因变红。
# 改为惰性加载：只有真正做实测时才需要，缺失时给出明确诊断。
WB = Path("D:/写作WorkBuddy")

_SIEVE = None
_CK = None


def load_sieve():
    """惰性加载本机筛子；缺失时抛带诊断信息的 RuntimeError。"""
    global _SIEVE, _CK
    if _SIEVE is not None:
        return _SIEVE, _CK
    if not WB.exists():
        raise RuntimeError(
            f"未找到本机写作系统目录：{WB}\n"
            "完整实测需要该目录下的 core/sieve.py 与 core/creative_kit.py。\n"
            "在无该依赖的环境（如 CI）下，可用 --help 验证脚本本身；\n"
            "语料不随仓库分发（版权原因），请用 --corpus 指定本地目录。"
        )
    if str(WB) not in sys.path:
        sys.path.insert(0, str(WB))
    try:
        from core import sieve as wb_sieve  # noqa: E402
        from core import creative_kit as ck  # noqa: E402
    except Exception as e:
        raise RuntimeError(
            f"加载本机筛子失败（{WB}）：{type(e).__name__}: {e}\n"
            "请确认本机写作系统可用，或改用 --help 验证脚本本身。"
        ) from e
    _SIEVE, _CK = wb_sieve, ck
    return _SIEVE, _CK


class _LazySieve:
    """代理对象：把 wb_sieve.attr 转发到惰性加载的真实模块。"""
    def __getattr__(self, name):
        return getattr(load_sieve()[0], name)


class _LazyKit:
    def __getattr__(self, name):
        return getattr(load_sieve()[1], name)


wb_sieve = _LazySieve()
ck = _LazyKit()


# ================================================================
# 语料源
# ================================================================
CORPUS_SOURCES = [
    {"name": "起点精选合集", "dir": Path(
        "D:/李紫圣/txt/txt/起点精选(1)/起点爆款小说/起点精选小说合集"),
     "role": "独立来源（未参与 2026-12-05 阈值标定的 13 部样本）"},
    {"name": "novels 语料库", "dir": Path("D:/novels"),
     "role": "本机标定语料主源（含 2026-12-05 标定用样本，故单独标注）"},
]

# 章节切分：起点/番茄系文本的常见标记
CHAPTER_PATTERNS = [
    re.compile(r"^\s*第\s*[0-9零一二三四五六七八九十百千两]+\s*[章节回卷部篇]\s*[^\n]{0,40}$"),
    re.compile(r"^\s*【第[0-9零一二三四五六七八九十百千两]+[章节卷]】"),
    re.compile(r"^\s*正文\s+第\s*[0-9零一二三四五六七八九十百千两]+\s*[章节回]"),
]


def split_chapters(text: str) -> list[str]:
    """按章节标记切分。返回非空章节列表。"""
    lines = text.split("\n")
    chapters, cur = [], []
    for ln in lines:
        s = ln.strip()
        if s and any(p.match(s) for p in CHAPTER_PATTERNS):
            if cur:
                chapters.append("\n".join(cur))
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        chapters.append("\n".join(cur))
    return [c for c in chapters if len(c.strip()) > 400]


def read_text(p: Path) -> str:
    for enc in ("utf-8", "gb18030", "gbk", "utf-8-sig"):
        try:
            return p.read_text(encoding=enc, errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
    return p.read_text(encoding="utf-8", errors="ignore")


# ================================================================
# 指标（口径与 core/sieve.py::count_words 一致 —— 单源真相）
# ================================================================
CJK_RE = re.compile(r"[一-鿿]")
QUOTE_OPEN = "“"


def cjk_count(s: str) -> int:
    return len(CJK_RE.findall(s or ""))


def sentences_of(text: str) -> list[str]:
    return wb_sieve.sentences_of(text)


def style_metrics(text: str) -> dict:
    """三项耦合指标的本体计算。口径：纯汉字数（与 sieve.count_words 同源）。"""
    sents = sentences_of(text)
    total_cjk = cjk_count(text)
    lens = [cjk_count(s) for s in sents if s.strip()]
    n_sent = len(lens) or 1
    avg = sum(lens) / n_sent if lens else 0.0
    short = sum(1 for L in lens if L <= 10) / n_sent if lens else 0.0
    # 对白占比：引号内汉字数 / 总汉字数
    quoted = sum(cjk_count(m) for m in re.findall(r"“[^”]*”", text or ""))
    dlg = quoted / total_cjk if total_cjk else 0.0
    return {
        "avg_sentence_len": round(avg, 3),
        "short_ratio_le10": round(short, 4),
        "dialogue_ratio": round(dlg, 4),
        "n_sent": n_sent,
        "total_cjk": total_cjk,
        "n_excl": text.count("！"),
        "n_dash": len(re.findall(r"—+", text or "")),
        "last_sent_cjk": cjk_count(sents[-1]) if sents else 0,
    }


def percentiles(vals: list[float]) -> dict:
    if not vals:
        return {}
    vs = sorted(vals)
    def q(p):
        if len(vs) == 1:
            return vs[0]
        k = (len(vs) - 1) * p
        f = int(k)
        c = min(f + 1, len(vs) - 1)
        return vs[f] + (vs[c] - vs[f]) * (k - f)
    return {"n": len(vs), "min": round(vs[0], 4), "p05": round(q(.05), 4),
            "p25": round(q(.25), 4), "p50": round(q(.50), 4),
            "p75": round(q(.75), 4), "p95": round(q(.95), 4),
            "max": round(vs[-1], 4), "mean": round(sum(vs) / len(vs), 4)}


# ================================================================
# 主实验
# ================================================================
def collect_corpus(per_book: int, max_books: int) -> list[dict]:
    out = []
    for src in CORPUS_SOURCES:
        if not src["dir"].exists():
            continue
        books = sorted([p for p in src["dir"].glob("*.txt")])
        if max_books:
            books = books[:max_books]
        for bp in books:
            try:
                text = read_text(bp)
            except Exception:
                continue
            chs = split_chapters(text)
            if not chs:
                continue
            # 均匀取样，避免只取开头（开头常有作品介绍）
            if len(chs) > per_book:
                step = len(chs) / per_book
                picked = [chs[int(i * step)] for i in range(per_book)]
            else:
                picked = chs
            for i, ch in enumerate(picked):
                out.append({"source": src["name"], "book": bp.stem,
                            "chapter_idx": i, "text": ch})
    return out


def run(per_book: int, max_books: int) -> dict:
    chapters = collect_corpus(per_book, max_books)
    rows = []
    rule_hits = Counter()
    rule_hits_by_book = {}
    for c in chapters:
        m = style_metrics(c["text"])
        try:
            rep = wb_sieve.check_chapter(c["text"], with_rhythm=False)
            hits = list(getattr(rep, "hits", []) or [])
            passed = bool(getattr(rep, "passed", True))
        except Exception as e:
            hits = []
            passed = None
            rows.append({"source": c["source"], "book": c["book"], "error": str(e)[:120]})
            continue
        hit_ids = []
        for h in hits:
            rid = getattr(h, "rule", None) or getattr(h, "id", None) or str(h)[:12]
            hit_ids.append(rid)
            rule_hits[rid] += 1
        rule_hits_by_book.setdefault(c["book"], Counter())[c["chapter_idx"]] = hit_ids
        rows.append({
            "source": c["source"], "book": c["book"], "chapter_idx": c["chapter_idx"],
            "passed": passed, "n_hits": len(hit_ids), "hits": hit_ids,
            "metrics": m,
        })

    ok_rows = [r for r in rows if "metrics" in r]
    n = len(ok_rows)
    passed_n = sum(1 for r in ok_rows if r["passed"])
    pass_rate = passed_n / n if n else 0.0

    # 分规则命中章数（不是命中处数）
    rule_chap = Counter()
    for r in ok_rows:
        for rid in set(r["hits"]):
            rule_chap[rid] += 1

    per_source = {}
    for s in {r["source"] for r in ok_rows}:
        sub = [r for r in ok_rows if r["source"] == s]
        sp = sum(1 for r in sub if r["passed"])
        per_source[s] = {"n": len(sub), "passed": sp,
                          "pass_rate": round(sp / len(sub), 4) if sub else 0.0}

    dist = {
        "avg_sentence_len": percentiles([r["metrics"]["avg_sentence_len"] for r in ok_rows]),
        "short_ratio_le10": percentiles([r["metrics"]["short_ratio_le10"] for r in ok_rows]),
        "dialogue_ratio": percentiles([r["metrics"]["dialogue_ratio"] for r in ok_rows]),
        "n_excl": percentiles([float(r["metrics"]["n_excl"]) for r in ok_rows]),
        "n_dash": percentiles([float(r["metrics"]["n_dash"]) for r in ok_rows]),
    }

    # 配方覆盖率：真人章节能否落入某条合法配方
    # 【键名必须与 config/creative_recipes.json 完全一致 —— 单源真相】
    # 实际键名："均句长" / "短句率(≤10字)" / "对白字数占比"
    recipes = ck.load_recipes()
    matched = Counter()
    unmatched_rows = []
    for r in ok_rows:
        obs = {"均句长": r["metrics"]["avg_sentence_len"],
               "短句率(≤10字)": r["metrics"]["short_ratio_le10"],
               "对白字数占比": r["metrics"]["dialogue_ratio"]}
        hit = None
        for name, spec in recipes.items():
            ok = True
            for k, v in obs.items():
                lo, hi = spec.get(k, [None, None])
                if lo is None:
                    continue
                if not (lo <= v <= hi):
                    ok = False
                    break
            if ok:
                hit = name
                break
        if hit:
            matched[hit] += 1
        else:
            unmatched_rows.append({"book": r["book"], "source": r["source"],
                                    "metrics": r["metrics"]})
    recipe_cover = (sum(matched.values()) / n) if n else 0.0

    # 风格类规则误伤（核心硬指标）
    STYLE_RULES = {"R07", "R15", "R16", "R17"}
    style_false_positive = [r for r in ok_rows
                            if not r["passed"] and set(r["hits"]) & STYLE_RULES]

    return {
        "experiment": "EXP-04",
        "title": "真人语料反向验收：筛子对人类作品的误判率全量实测",
        "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "sieve_impl": "D:/写作WorkBuddy/core/sieve.py",
        "recipes_impl": "D:/写作WorkBuddy/core/creative_kit.py :: load_recipes()",
        "corpus": {
            "sources": [{"name": s["name"], "dir": str(s["dir"]), "role": s["role"]}
                        for s in CORPUS_SOURCES],
            "per_book_sample": per_book,
            "max_books_per_source": max_books or "all",
            "chapter_split": "正则匹配「第N章/回/卷/篇」类标记；过滤 <400 字符的残段",
        },
        "headline": {
            "n_chapters": n,
            "passed": passed_n,
            "pass_rate": round(pass_rate, 4),
            "pass_rate_pct": f"{pass_rate:.2%}",
            "style_rule_false_positive_chapters": len(style_false_positive),
            "style_false_positive_rate": round(len(style_false_positive) / n, 4) if n else 0.0,
            "recipe_coverage_rate": round(recipe_cover, 4) if n else 0.0,
        },
        "per_source": per_source,
        "rule_chapter_hit_counts": dict(rule_chap.most_common()),
        "rule_hit_instances": dict(rule_hits.most_common()),
        "human_distribution": dist,
        "recipe_match_histogram": dict(matched.most_common()),
        "recipe_unmatched_examples": unmatched_rows[:10],
        "verdict": {
            "statement": (
                f"真人语料 {n} 章实测：筛子通过率 {pass_rate:.2%}"
                f"（{passed_n}/{n}）；风格类规则（R07/R15/R16/R17）误伤 "
                f"{len(style_false_positive)} 章（{len(style_false_positive)/n:.2%}）；"
                f"合法配方覆盖率 {recipe_cover:.2%}。"
            ),
            "hard_criterion": (
                "风格类规则对真人作品的误判率应趋近 0 —— "
                "真人作品被判风格红灯，只能说明阈值未按人类分布标定，"
                "不能说明作品质量差。这是判据正确性的硬指标。"
            ),
            "caveats": [
                "章节切分采用公开正则，边界章可能切得不理想；第三方可用同规则复现",
                "筛子对不同小说类型（都市/玄幻/历史）的阈值敏感度未分层统计",
                "本实验测的是当前 config/*.json 的配置，不是所有可能配置",
                "D:/novels 中含 2026-12-05 标定用样本，故与起点合集分源报告",
            ],
        },
        "rows": ok_rows,
    }


def render(res: dict) -> str:
    L = []
    a = L.append
    a("=" * 84)
    a("EXP-04 · 真人语料反向验收（筛子对人类作品的误判率全量实测）")
    a("=" * 84)
    a(f"时间：{res['ts']}")
    a(f"被测实现：{res['sieve_impl']}")
    a(f"配方来源：{res['recipes_impl']}")
    a("")
    a("【语料】")
    for s in res["corpus"]["sources"]:
        a(f"  · {s['name']}  ({s['dir']})")
        a(f"      角色：{s['role']}")
    a(f"  每书抽章：{res['corpus']['per_book_sample']} · "
      f"每源书数上限：{res['corpus']['max_books_per_source']}")
    a(f"  切分规则：{res['corpus']['chapter_split']}")
    a("")
    h = res["headline"]
    a("【核心指标】")
    a(f"  真人章节数        {h['n_chapters']}")
    a(f"  筛子通过          {h['passed']}  →  通过率 {h['pass_rate_pct']}")
    a(f"  风格类规则误伤    {h['style_rule_false_positive_chapters']} 章 "
      f"→ {h['style_false_positive_rate']:.2%}")
    a(f"  合法配方覆盖率    {h['recipe_coverage_rate']:.2%}")
    a("")
    a("【分源通过率】")
    for k, v in res["per_source"].items():
        a(f"  {k:<16}{v['passed']}/{v['n']}  = {v['pass_rate']:.2%}")
    a("")
    a("【规则命中（章数）】")
    for k, v in list(res["rule_chapter_hit_counts"].items())[:14]:
        a(f"  {k:<8}{v:>6} 章")
    a("")
    a("【人类文体分布（真实分位）】")
    d = res["human_distribution"]
    for k in ("avg_sentence_len", "short_ratio_le10", "dialogue_ratio"):
        v = d.get(k, {})
        if v:
            a(f"  {k:<20} n={v['n']:<5} min={v['min']:<8} p05={v['p05']:<8} "
              f"p25={v['p25']:<8} p50={v['p50']:<8} p75={v['p75']:<8} p95={v['p95']:<8} max={v['max']}")
    a("")
    a("【配方命中分布】")
    for k, v in list(res["recipe_match_histogram"].items())[:10]:
        a(f"  {k:<22}{v:>6} 章")
    a("")
    a("【裁决】")
    a(f"  {res['verdict']['statement']}")
    a(f"  硬指标定义：{res['verdict']['hard_criterion']}")
    a("")
    a("【诚实边界】")
    for c in res["verdict"]["caveats"]:
        a(f"  · {c}")
    a("=" * 84)
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=3, help="每本书抽几章")
    ap.add_argument("--max-books", type=int, default=0, help="每源最多取几本书（0=全部）")
    ap.add_argument("--json", help="结果 JSON 输出路径")
    args = ap.parse_args()
    res = run(args.sample, args.max_books)
    print(render(res))
    if args.json:
        p = Path(args.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写出：{p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
