"""把审计结果导出成便于逐行查看的 CSV。

`reports/` 下的产物:

  README.md              说明与统计
  by_code.csv            故障码汇总 (38 行)
  albums.csv             每张不过的专辑一行, 含分类与主因
  name_review.csv        专辑名不过的明细, 每行附「判定修法」
  diagnostics_<检查>.csv 诊断明细, 按检查拆分 (单个文件都好翻)

`name_review.csv` 的「判定修法」不是猜的: 脚本对该专辑重跑校验器, 逐个尝试
下列修法, 记录哪一种组合能让它通过 (或都不行)。

  A  后缀剥离改成通用形态 (库里写的演奏者与工具算出的不一致时, 现在剥不掉)
  B  比对时削掉工具自己加的注解 (括号说明 / for 配器 / in 调性 / 作品号尾巴)
  C  作曲家前缀支持逗号连列 (`Albinoni T, Benda F, Pokorný FX: ...`)

用法:
    uv run python scripts/export_review_csv.py --report /tmp/audit_v2.json \
        --snapshot /home/winterreise/DemoProjects/snapshot.jsonl.gz
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from tag_muse.audit import (
    _album_works,
    _listing_of,
    _programme,
    album_fault,
    audit_track,
    directory_album_key,
    format_performers,
)
from tag_muse.classical import Policy

ORDER = ["inputs", "positions", "continuity", "prefixes", "program", "name", "composers"]

STAGE_MEANING = {
    "inputs": "轨道本身没解析通过",
    "positions": "碟号/轨号问题",
    "continuity": "乐章编号不连续",
    "prefixes": "缺作曲家前缀",
    "program": "算不出规范节目单",
    "name": "专辑名没认领清单",
    "composers": "作曲家摘要",
}

# ---------------------------------------------------------------- 修法 A
# 库里的 ` - 演奏者 (年份)` 用了与工具算出的不同的拼写/数量, 精确匹配剥不掉。
GENERIC_SUFFIX = re.compile(r" - [^()]*\(\d{4}(?:, \d{4})*\)\s*$")
DISC_MARK = re.compile(r" \(CD [0-9]+\)$")

# ---------------------------------------------------------------- 修法 B
PAREN = re.compile(r"\s*\([^()]*\)")
CATALOGUE_TAIL = re.compile(
    r"\s*(?:,?\s*(?:Op|BWV|K|KV|RV|WoO|Hob|Wq|H|D|W)\.?\s*[0-9]+[a-z]?"
    r"(?:\s*No\.?\s*[0-9]+)?)+\s*$",
    re.IGNORECASE,
)
FORCES = re.compile(r"\s+for\s+[^,;]+", re.IGNORECASE)
TONALITY = re.compile(r"\s+in\s+[A-G][^,;]*", re.IGNORECASE)


def reduced(label: str) -> str:
    """工具标签削掉自己加的注解后的形态。"""
    text = label
    for _ in range(6):
        before = text
        text = PAREN.sub("", text)
        text = CATALOGUE_TAIL.sub("", text)
        text = FORCES.sub("", text)
        text = TONALITY.sub("", text)
        text = text.strip()
        if text == before:
            break
    return text


# ---------------------------------------------------------------- 修法 C
def short_names(prefixes: tuple[str, ...]) -> set[str]:
    """专辑涉及作曲家的所有写法 (用于识别连列前缀)。"""
    names: set[str] = set()
    for prefix in prefixes:
        label = prefix.rstrip(": ").strip()
        if label:
            names.add(label)
            names.add(label.split()[0])
    return names


def strip_composer_prefixes(listing: str, names: set[str], *, multi: bool) -> str:
    """剥掉作曲家前缀。multi=True 时也认逗号连列的形态。"""
    if not multi:
        for name in sorted(names, key=len, reverse=True):
            listing = re.sub(rf"(?:^|(?<=; )){re.escape(name)}: ", "", listing)
        return listing.strip()

    pattern = re.compile(r"(?:^|(?<=; ))([^:;()]{2,100}): ")

    def replace(match: re.Match[str]) -> str:
        head = match.group(1)
        parts = [part.strip() for part in head.split(",")]
        if parts and all(part in names for part in parts):
            return ""
        return match.group(0)

    previous = None
    while previous != listing:
        previous = listing
        listing = pattern.sub(replace, listing)
    return listing.strip()


def listing_variant(album: str, names: set[str], *, multi: bool, generic_suffix: bool) -> str:
    """按选定的修法 A / C 得到待判定的清单。"""
    listing = album
    disc = DISC_MARK.search(listing)
    if disc:
        listing = listing[: disc.start()]
    if generic_suffix:
        previous = None
        while previous != listing:
            previous = listing
            listing = GENERIC_SUFFIX.sub("", listing).strip()
    return strip_composer_prefixes(listing, names, multi=multi)


def _offending(listing: str, works: tuple, groupings: tuple[str, ...], policy: Policy) -> str:
    """复现故障文字里的那一段, 以便并排查看。

    故障文字有三种形态, 段的位置不同:
      "'X' accounts for no work: ..."        段在引号里
      "'X' is not a count of 'Y'."           段在第一个引号里
      "The title accounts for 6 of 7 works; 'Y' is not named."   段在分号后的引号里
    引号本身也可能被库名里的撇号弄乱 (`Overture 'La calamita de' cuori'`),
    那时取不到段, 就返回整条故障文字。
    """
    try:
        fault = album_fault(works, groupings, (), listing, policy)
    except Exception:  # noqa: BLE001
        return ""
    if not fault:
        return ""
    found = re.search(r"'([^']*)' accounts for", fault)
    if found:
        return found.group(1)
    found = re.search(r"'([^']*)' is not a count of", fault)
    if found:
        return found.group(1)
    found = re.search(r"not named\.?$", fault)
    if found:
        # 取最后一个引号对
        pairs = re.findall(r"'([^']*)'", fault)
        if pairs:
            return pairs[-1]
    return fault


def _fold(text: str) -> str:
    """比对用的折叠: 去重音、去标点、转小写。"""
    import unicodedata

    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text.lower())).strip()


def _closest(segment: str, works: tuple) -> str:
    """段最像哪一个作品标签, 便于逐行判断差异在哪。"""
    if not segment:
        return ""
    target = _fold(segment)
    if not target:
        return ""
    best = ""
    best_score = 0.0
    for work in works:
        for form in (work.label, reduced(work.label)):
            candidate = _fold(form)
            if not candidate:
                continue
            shorter, longer = sorted((target, candidate), key=len)
            if not shorter:
                continue
            overlap = sum(1 for ch in set(shorter) if ch in longer) / len(set(shorter))
            score = overlap * (0.5 + 0.5 * len(shorter) / len(longer))
            if score > best_score:
                best_score = score
                best = form
    return best if best_score > 0.4 else ""


def verdict(
    album_tag: str,
    works: tuple,
    groupings: tuple[str, ...],
    suffix: str,
    prefixes: tuple[str, ...],
    policy: Policy,
) -> tuple[str, str]:
    """返回 (判定修法, 库写的段)。

    判定是能让这张专辑通过的最小修法组合, 或「都修不好」。
    """
    names = short_names(prefixes)
    plain = _listing_of(album_tag, suffix, prefixes)
    generic = listing_variant(album_tag, names, multi=False, generic_suffix=True)
    multi_plain = listing_variant(album_tag, names, multi=True, generic_suffix=False)
    multi_generic = listing_variant(album_tag, names, multi=True, generic_suffix=True)

    from dataclasses import replace

    reduced_works = tuple(replace(work, label=reduced(work.label)) for work in works)

    trials = [
        ("A", works, generic),
        ("B", reduced_works, plain),
        ("C", works, multi_plain),
        ("A+B", reduced_works, generic),
        ("A+C", works, multi_generic),
        ("B+C", reduced_works, multi_plain),
        ("A+B+C", reduced_works, multi_generic),
    ]
    for name, pool, listing in trials:
        try:
            if album_fault(pool, groupings, (), listing, policy) is None:
                return name, ""
        except Exception:  # noqa: BLE001
            continue
    return "都修不好", _offending(plain, works, groupings, policy)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--out", default=Path("reports"), type=Path)
    args = parser.parse_args()

    policy = Policy()
    data = json.loads(args.report.read_text(encoding="utf-8"))
    albums = data["albums"]
    diagnostics = data["diagnostics"]
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    by_path: dict[str, str] = {}
    for album in albums:
        for member in album["members"]:
            by_path[member] = album["key"]
    keys = {a["key"] for a in albums}

    def album_of(path: str) -> str | None:
        return path if path in keys else by_path.get(path)

    codes: dict[str, Counter] = defaultdict(Counter)
    for d in diagnostics:
        key = album_of(d["path"])
        if key:
            codes[key][d["code"]] += 1

    failing_keys = {
        album["key"]
        for album in albums
        if (album.get("checks") or {}).get("inputs") == "passed"
        and any(v == "failed" for v in (album.get("checks") or {}).values())
    }
    records: dict[str, list[dict]] = defaultdict(list)
    library_name: dict[str, str] = {}
    with gzip.open(args.snapshot, "rt", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if "path" not in record:
                continue
            key = directory_album_key(record["path"])
            if key not in failing_keys:
                continue
            records[key].append(record)
            library_name.setdefault(key, str(record["tags"].get("©alb", [""])[0]))

    print(f"失败专辑 {len(failing_keys):,}, 取到轨道 {sum(len(v) for v in records.values()):,}")

    rows_name: list[list[object]] = []
    for key in sorted(failing_keys):
        parts = records.get(key)
        if not parts:
            continue
        members = [audit_track(part, policy) for part in parts]
        tracks = tuple(
            sorted(
                (m.info.value for m in members if m.info.value is not None),
                key=lambda t: (t.disc_number, t.track_number),
            )
        )
        if not tracks:
            continue
        programme = _programme(tracks, policy)
        try:
            works = _album_works(programme, policy)
        except Exception:  # noqa: BLE001
            continue
        if not works:
            continue
        groupings = tuple(t.metadata.grouping.value or "" for t in programme)
        try:
            performers = format_performers(programme, policy)
        except Exception as error:  # noqa: BLE001
            # 工具把这类专辑记作 performer_kind_conflict / performer_name_collision。
            # 它同样阻断名字检查, 所以照样列出来, 只是判定写清原因。
            rows_name.append(
                [
                    library_name.get(key, ""),
                    key,
                    len(tracks),
                    f"演奏者类型冲突: {error}",
                    "",
                    "",
                    "",
                    ", ".join(work.label for work in works[:8]),
                    tracks[0].album,
                ]
            )
            continue
        years = ", ".join(sorted({t.year for t in programme}))
        suffix = f" - {performers} ({years})"
        prefixes = tuple(dict.fromkeys(policy.composer_label(t.composer) + ": " for t in programme))

        album_tag = tracks[0].album
        label, segment = verdict(album_tag, works, groupings, suffix, prefixes, policy)
        # 便于逐行判断: 段与最接近的作品标签并排, 以及工具认为对不上的原因。
        try:
            fault = (
                album_fault(works, groupings, (), _listing_of(album_tag, suffix, prefixes), policy)
                or ""
            )
        except Exception:  # noqa: BLE001
            fault = ""
        rows_name.append(
            [
                library_name.get(key, ""),
                key,
                len(tracks),
                label,
                segment,
                _closest(segment, works),
                fault,
                ", ".join(work.label for work in works[:8]),
                album_tag,
            ]
        )

    rows_name.sort(key=lambda r: (str(r[3]), str(r[0])))

    with (out / "name_review.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "编号",
                "专辑名(库)",
                "专辑key",
                "轨道数",
                "判定修法",
                "库写的段",
                "最接近的作品标签",
                "工具报的原因",
                "工具的全部标签",
                "库名原样",
            ]
        )
        for index, row in enumerate(rows_name, start=1):
            writer.writerow([index, *row])

    # ---------------------------------------------------------- albums.csv
    album_rows: list[dict[str, object]] = []
    for album in albums:
        checks = album.get("checks") or {}
        failed = [n for n in ORDER if checks.get(n) == "failed"]
        if not failed and checks.get("inputs") == "passed":
            continue
        key = album["key"]
        counter = codes.get(key, Counter())
        stage = failed[0] if failed else "inputs"
        album_rows.append(
            {
                "专辑名(库)": library_name.get(key, ""),
                "专辑key": key,
                "轨道数": len(album["members"]),
                "第一个失败检查": stage,
                "该检查含义": STAGE_MEANING.get(stage, ""),
                "失败检查": "+".join(failed) if failed else "(仅阻断, 未失败)",
                "主因码": counter.most_common(1)[0][0] if counter else "",
                "各码条数": "; ".join(f"{c}×{n}" for c, n in counter.most_common()),
            }
        )
    album_rows.sort(key=lambda r: (str(r["第一个失败检查"]), str(r["主因码"]), str(r["专辑key"])))
    with (out / "albums.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(album_rows[0].keys()))
        writer.writeheader()
        writer.writerows(album_rows)

    # ---------------------------------------------------------- by_code.csv
    per_code: dict[str, dict[str, object]] = {}
    for d in diagnostics:
        entry = per_code.setdefault(
            d["code"],
            {"count": 0, "checks": Counter(), "albums": set(), "sample": d["message"]},
        )
        entry["count"] += 1
        entry["checks"][d["check"]] += 1
        key = album_of(d["path"])
        if key:
            entry["albums"].add(key)
    with (out / "by_code.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["码", "条数", "影响专辑数", "检查", "样例消息"])
        for code, entry in sorted(per_code.items(), key=lambda kv: -kv[1]["count"]):
            writer.writerow(
                [
                    code,
                    entry["count"],
                    len(entry["albums"]),
                    "; ".join(entry["checks"]),
                    entry["sample"],
                ]
            )

    # ---------------------------------------------------------- diagnostics_*.csv
    per_check: dict[str, list[dict]] = defaultdict(list)
    for d in diagnostics:
        per_check[d["check"]].append(d)
    for check, items in sorted(per_check.items()):
        safe = check.replace(".", "_")
        with (out / f"diagnostics_{safe}.csv").open(
            "w", newline="", encoding="utf-8-sig"
        ) as handle:
            writer = csv.writer(handle)
            writer.writerow(["编号", "专辑key", "码", "状态", "消息", "路径"])
            for index, d in enumerate(items, start=1):
                writer.writerow(
                    [
                        index,
                        album_of(d["path"]) or "",
                        d["code"],
                        d["status"],
                        d["message"],
                        d["path"],
                    ]
                )

    # ---------------------------------------------------------- README
    summary = data["summary"]
    tallies = Counter(row[3] for row in rows_name)
    readme = [
        "# 审计结果浏览说明",
        "",
        f"来源报告: `{args.report}`",
        "",
        "## 总览",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 轨道 | {summary['tracks']:,} (通过 {summary['tracks_passed']:,}, "
        f"{summary['tracks_passed'] / summary['tracks']:.1%}) |",
        f"| 专辑 | {summary['albums']:,} (通过 {summary['albums_passed']:,}, "
        f"{summary['albums_passed'] / summary['albums']:.1%}) |",
        f"| 诊断 | failed {summary['failed']:,} / blocked {summary['blocked']:,} |",
        "",
        "## 文件",
        "",
        "| 文件 | 行数 | 用途 |",
        "|---|---|---|",
        f"| `by_code.csv` | {len(per_code)} | 故障码汇总, 先看这个了解全局 |",
        f"| `albums.csv` | {len(album_rows):,} | 每张不过的专辑一行 |",
        f"| `name_review.csv` | {len(rows_name):,} | 专辑名不过的明细, 含判定修法 |",
        "| `diagnostics_*.csv` | — | 每个检查一个文件, 逐条诊断 |",
        "",
        "## 建议的浏览顺序",
        "",
        "1. `by_code.csv` —— 38 行, 看全貌",
        "2. `albums.csv` —— 2,496 行, 按最上游的失败检查分组, 先看 `positions` 那 77 张",
        "   (全是 `incomplete_discs` 的误报, 工具的问题)",
        "3. `name_review.csv` —— 1,430 行, 按「判定修法」排序, 先看 `A` 和 `B`",
        "4. `diagnostics_*.csv` —— 需要逐条追究某个检查时再打开",
        "",
        "## `albums.csv` 怎么读",
        "",
        "按「第一个失败检查」排序, 这是最上游的问题; 修好它, 下游会自动重算。",
        "",
        "| 列 | 含义 |",
        "|---|---|",
        "| 第一个失败检查 | 该专辑最上游失败的检查 |",
        "| 失败检查 | 全部失败的检查, 用 `+` 连接 |",
        "| 主因码 | 条数最多的故障码 |",
        "| 各码条数 | 所有故障码的条数, 便于判断主次 |",
        "",
        "## `name_review.csv` 的判定修法",
        "",
        "每一行都**重跑了校验器**, 逐个尝试下列修法, 记录能让它通过的最小组合。",
        "",
        "| 判定 | 含义 | 数量 |",
        "|---|---|---|",
        f"| `A` | 后缀剥离改成通用形态 | {tallies.get('A', 0)} |",
        f"| `B` | 比对时削掉工具自己加的注解 | {tallies.get('B', 0)} |",
        f"| `A+B` | 两者都要 | {tallies.get('A+B', 0)} |",
        f"| `A+C` | 通用后缀 + 多作曲家前缀 | {tallies.get('A+C', 0)} |",
        f"| `B+C` | 注解容错 + 多作曲家前缀 | {tallies.get('B+C', 0)} |",
        f"| `A+B+C` | 三者都要 | {tallies.get('A+B+C', 0)} |",
        f"| `都修不好` | 需人工定夺或改声明数据 | {tallies.get('都修不好', 0)} |",
        f"| 演奏者类型冲突 | 工具自己也报错了, 不是名字问题 | "
        f"{sum(v for k, v in tallies.items() if k.startswith('演奏者类型冲突'))} |",
        "",
        "「修法」的含义是**加上它就能过**, 不代表这个修法本身是对的 —— 需要你判断。",
        "",
        "修法说明:",
        "",
        "- **A**: 库里写的演奏者与工具算出的拼写/数量不一致时, 现在的精确匹配剥不掉",
        "  尾部 ` - 演奏者 (年份)`, 于是它被当成清单的一部分。",
        "- **B**: 工具的标签带自己加的注解 (`Flute Concerto (arrangement of ..., Wq.22)`),",
        "  而库里只写主体 (`Flute Concerto`)。",
        "- **C**: 库里把多个作曲家连列 (`Albinoni T, Benda F, Pokorný FX: ...`),",
        "  现在只认单个前缀。",
        "- **D** (不在判定里): 库里用「集合名 + 作品号」命名整张",
        "  (`Esquisses Op.63`), 工具却展开成单曲。这需要声明, 无法自动修。",
        "",
        "## 已知的三处「工具自己错」",
        "",
        "1. `incomplete_discs` (145 张) **全部是误报**。`--album-scope` 默认把盒装按目录拆成",
        "   每碟一张专辑, 但标签 `disk`/`disks` 写的是全盒碟号 (`71/171`), 工具按「本专辑只",
        "   应有 1 碟」判定。**「碟」的检查与「专辑」的切分口径不一致。**",
        "2. `artist_count_mismatch` (7,123 条 / 478 张) 的消息",
        "   `Artist count does not fit the configured scoring policy.` **不含任何数据**,",
        "   且它阻断了 425 张的名字检查。",
        "3. `composer_prefix_required` (96 张) 中 94 张是「以演奏者为中心」的专辑,",
        "   即用户明确暂缓的那一类, 先标记不过符合预期。",
    ]
    (out / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")

    print("写出:")
    for path in sorted(out.iterdir()):
        if path.is_file():
            lines = sum(1 for _ in path.open(encoding="utf-8-sig", errors="replace")) - 1
            print(f"  {path.name:<30} {lines:>7,} 行  {path.stat().st_size / 1024:>8.0f} KB")
    print("\n判定分布:")
    for label, count in tallies.most_common():
        print(f"  [{count:>5}] {label}")


if __name__ == "__main__":
    main()
