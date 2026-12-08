# TagMuse 命名规则与检查功能设计

> 基于 84,800 首曲目、6,490 张专辑的数据扫描，总结现有命名规则和可实现的检查/修复功能。

## 数据概览

- **格式分布**: MP4 84,796 / MP3 4
- **Tag keys**: 45 种 (`©gen`, `©nam`, `©ART`, `©alb`, `trkn`, `©wrt`, `aART`, `disk`, `©day`, `©cmt`, `tmpo` ...)
- **Album 格式**: 新格式 ~5,842 / 旧格式(点号) ~202 / 多作曲家 ~287 / 无作曲家前缀 ~121 / 合辑 ~38
- **Title 格式**: 有序号 `N. Movement` ~23,911 / 无序号 ~6,053
- **Genre**: 仅 13 个值, `Baroque`/`Romanticism`/`Classical` 占 >99%

---

## 零、Tag Field 分类 (Group 1: Field Existence)

> 基于 84,800 首曲目的 45 种 tag key 扫描结果。

### Required Fields（缺失 = error）

| Field | 覆盖率 | 含义 |
|-------|--------|------|
| `©nam` | 100% | Title / 曲名 |
| `©ART` | 100% | Artist / 演奏者 |
| `©alb` | 100% | Album / 专辑名 |
| `©gen` | 100% | Genre / 流派 |
| `©wrt` | 99.9% | Composer / 作曲家 |
| `trkn` | 100% | Track Number / 曲目号 |
| `aART` | 99.9% | Album Artist |
| `disk` | 99.7% | Disc Number / 碟号 |
| `©day` | 97.6% | Date / 年份 |
| `©grp` | 97.7% | Grouping / 作品分组 |

### Optional Fields（第一阶段不检查）

> 其余所有字段均为 optional，不触发任何检查。待后续阶段逐步加入 forbid / content-check 规则。

| Field | 覆盖率 | 含义 |
|-------|--------|------|
| `©too` | 100% | Encoding Tool (iTunes) |
| `©cmt` | 49.1% | Comment |
| `tmpo` | 24.5% | Tempo / BPM |
| `soco` | 7.1% | Sort Composer |
| `soaa` | 5.8% | Sort Album Artist |
| `cpil` | 1.6% | Compilation flag |
| `cprt` | 0.8% | Copyright |
| `©con` | 0.5% | Conductor |
| `©pub` | 0.4% | Publisher |
| `desc` | 0.3% | Description |
| `soal` | 0.2% | Sort Album |
| `soar` | 0.1% | Sort Artist |
| `rtng` | 0.1% | Rating |
| `pgap` | 0.1% | Gapless playback |
| `sonm` | 0.1% | Sort Name |
| `©wrk` | 0.0% | Work name |
| `©lyr` | 0.0% | Lyrics author |
| `atID` | 0.0% | Artist ID |
| `cnID` | 0.0% | Store/Content ID |
| `flvr` | 0.0% | Content flavor |
| `geID` | 0.0% | Genre ID |
| `plID` | 0.0% | Playlist ID |
| `sfID` | 0.0% | Storefront ID |
| `stik` | 0.0% | Media kind |
| `xid` | 0.0% | XID (vendor) |
| MP3 ID3 | 0.0% | TIT1/TIT2/TALB/TPE1/TPE2/TCOM/TCON/TRCK/TPOS/TDRC |

---

## Lark DSL 设计

> 方案 A: Python Rule class 作为底层引擎，Lark 解析 `.tagmuse` DSL 文件生成 Rule 对象。
> 规则文件由用户编写/编辑，非程序员也能读改，可分享、可配置。

### 架构

```
.tagmuse 规则文件（用户编写）
    │  Lark 解析 (grammar.tagmuse.lark)
    ▼
AST → Rule 对象（Python dataclass）
    │  运行
    ▼
Checker → Issue[]
```

### DSL 语法概览

每条规则是一个声明式语句块：

```text
rule <rule-id>:
    severity <error|warning|info>
    on <track|album|any field>
    [where <condition> [, and <condition>]*]
    <action>+
    message "<template>"
```

**Action 类型**：

| Action | 语法 | 含义 |
|--------|------|------|
| `require` | `require f1, f2, ...` | 字段必须存在 |
| `recommend` | `recommend f1, f2, ...` | 建议字段存在 |
| `forbid` | `forbid f1, f2, ...` | 字段不得存在 |
| `forbid-matching` | `forbid-matching /regex/` | 字段名不得匹配正则 |
| `must match` | `field must match /regex/` | 字段值必须匹配 |
| `must not match` | `field must not match /regex/` | 字段值不得匹配 |
| `in` | `field in ["v1", "v2"]` | 字段值必须在列表中 |
| `negate` | `negate` | 反转 in 判断（不在列表中） |

### Group 1: Field Existence 规则（第一批实现）

```text
# rules/field_existence.tagmuse

rule required-fields:
    severity error
    on track:
        require ©nam, ©ART, ©alb, ©gen, ©wrt, trkn, aART, disk, ©day, ©grp
    message "缺少必需字段: {missing}"
```

### 对应的 Lark Grammar (`grammar.tagmuse.lark`)

```lark
?start: rule+

rule: "rule" IDENTIFIER ":"
      severity
      scope
      conditions?
      action+
      message?

severity: "severity" ("error" | "warning" | "info")
scope: "on" ("track" | "album" | "any" "field")

conditions: condition ("," "and" condition)*
?condition: where_clause | for_clause
where_clause: "where" expr
for_clause: "for" ("track" | "field") "where" expr

action: require_action | recommend_action | forbid_action
      | forbid_matching_action | must_match_action
      | must_not_match_action | in_list_action
      | negate_action

require_action: "require" field_list
recommend_action: "recommend" field_list
forbid_action: "forbid" field_list
forbid_matching_action: "forbid-matching" REGEX
must_match_action: FIELD_REF "must" "match" REGEX
must_not_match_action: FIELD_REF "must" "not" "match" REGEX
in_list_action: FIELD_REF "in" "[" string_list "]"
negate_action: "negate"

?expr: FIELD_REF
     | STRING
     | REGEX
     | expr "and" expr
     | expr "or" expr
     | "not" expr
     | expr "startswith" expr
     | expr "matches" REGEX
     | expr "in" "[" string_list "]"
     | expr ">" NUMBER
     | expr "<" NUMBER
     | expr "=" NUMBER
     | "group" "(" NUMBER ")" "in" FIELD_REF      // regex capture group cross-reference

field_list: FIELD_REF ("," FIELD_REF)*
string_list: STRING ("," STRING)*

message: "message" STRING
suggest: "suggest" STRING

FIELD_REF: /©?[a-zA-Z]{2,4}[a-zA-Z0-9]*/
IDENTIFIER: /[a-z][a-z0-9_-]*/
STRING: /"([^"\\]|\\.)*"/
REGEX: /\/([^\/\\]|\\.)+\/[a-z]*/
NUMBER: /\d+/

%import common.WS
%ignore WS
%ignore /#.*/
```

### 实现要点

1. **`Rule` 对象是 dataclass**，字段：`id`, `severity`, `scope`, `conditions`, `actions`, `message`
2. **Lark `Transformer`** 把 AST 节点映射到 `Rule` / `Condition` / `Action` dataclass
3. **`Checker`** 接收 `list[Rule]`，遍历每个 track，对每条 rule 执行 action，收集 `Issue`
4. **用户可扩展**：在 `~/.tagmuse/rules/` 或 项目根目录放 `.tagmuse` 文件即可加载自定义规则

### Album 结构

```
{Bach JS}: {Organ Works} - {A, B} ({1999}, {2000}) ({CD 1})
  ↑            ↑              ↑         ↑            ↑
Composer:     Work(s)      Performers  Year(s)    Multi-disc
```

| 部分 | 规则 | 示例 |
|---|---|---|
| **Composer** | `Lastname Initials`（首字母大写），多人用 `, ` 分隔 | `Brahms J`, `Bach CPE`, `van Beethoven L` |
| **Works** | 同作曲家多作品用 `, ` 分隔；**跨作曲家**用 `; ` 分隔 | `Piano Quintet, Clarinet Quintet`；`Violin Concerto; Schumann R: Violin Sonata` |
| **Performers** | `, ` 分隔 | `Kanawa, Otter, Solti` |
| **Years** | `, ` 分隔，括号内 | `(1999, 2000)` |
| **Multi-disc** | `(CD N)` 后缀，N 不带前导零 | `(CD 1)`, `(CD 2)` |

**跨作曲家专辑的 Album 命名**：

有两种写法都视为新格式：

- **逗号+冒号**（多作曲家共用一个冒号）：`Berg A, van Beethoven L: Violin Concerto - Faust, Abbado (2010)`
- **分号**（每个作曲家有独立冒号）：`Alkan C: Sonate de concert; Chopin F: Cello Sonata - Gerhardt, Osborne (2008)`

### Title 结构

```
{Brahms}: {Piano Quintet in F Minor, Op.34} - {1. Allegro non troppo}
   ↑            ↑                                     ↑
Composer:     Work name                            N. MovementName
```

- **单作曲家 album**：title **不加** `Composer:` 前缀（album 已说明）
- **多作曲家 album**：title **必须加** `Composer:` 前缀区分归属
- **Semicolon album**：title 也加 `Composer:` 前缀
- **Movement 格式**：`N. MovementName`（`N.` 后有一个空格，Movement 标题用英文原文）

### Composer Tag 值 (`©wrt`)

新格式：`Tomaso Albinoni (1671 - 1751)` — 全名 + 空格-空格 + 生卒年

---

## 二、旧格式（待迁移）

| 维度 | 旧格式 | 新格式 |
|---|---|---|
| Album Composer | `J.S.Bach`, `W.A.Mozart` | `Bach JS`, `Mozart WA` |
| 分隔符 | `&` | `, ` |
| Album 结构 | 无冒号 `J.S.Bach Organ Works - A & B` | 冒号分隔 `Bach JS: Organ Works - A, B` |
| Composer Tag | `A.Arensky`（点号、无生卒年） | `Anton Arensky (1861 - 1906)` |
| 年份括号 | `(1999 & 2000)` | `(1999, 2000)` |

---

## 三、Album 分类

### 按结构分类

| 类别 | 数量 | 示例 |
|---|---|---|
| 单作曲家、单作品 | ~399 | `Alkan C: Concerto for Solo Piano - Hamelin (1992)` |
| 单作曲家、多作品 | ~4,409 | `Schumann R: Papillons, Carnaval, Kreisleriana - Cortot (1935, 1937)` |
| 多作曲家（逗号分隔） | ~82 | `Brahms J, Schumann R: Piano Quintet - ...` |
| 分号分隔作品 | ~391 | `Allegri G: Miserere; da Palestrina GP: Missa Papae Marcelli - ...` |
| 旧点号格式 | ~202 | `J.S.Bach Organ Works - Schweitzer (1935)` |
| 编译/无作曲家前缀 | ~1,007 | `RCA Red Seal Best 100 - CD 001 ...` 、 `David Oistrakh The Complete EMI Recordings` |

---

## 四、可实现的检查规则

### A. Album 级别

| ID | 规则 | 检查内容 | 可自动修复 |
|---|---|---|---|
| A1 | `composer-format-dots` | Album 中 `J.S.Bach` → 应改为 `Bach JS` | ⚠️ 需映射表 |
| A2 | `composer-colon-missing` | 旧格式无冒号 `J.S.Bach Organ Works` → 应加冒号 | ⚠️ 需映射表 |
| A3 | `separator-ampersand` | 年份/演奏者中 `&` → 应改为 `, ` | ✅ |
| A4 | `year-missing` | Album 名称缺少年份或年份不在括号内 | ❌ |
| A5 | `multidisc-format` | `(CD 01)` → 应统一为 `(CD 1)` | ✅ |
| A6 | `trailing-space` | Album 名末尾有多余空格 | ✅ |
| A7 | `album-works-vs-titles` | Album 名声称的作品与 title 实际作品交叉验证 | ❌ |
| A8 | `composer-album-vs-tag` | Album composer 和 `©wrt` tag 是否匹配（如 `Bon` vs `Venezia` 是别名问题） | ❌ |
| A9 | `year-album-vs-tag` | Album 年份和 `©day` tag 是否一致（跨 CD 合集里单个 track 年份可能不同） | ❌ |

### B. Title 级别

| ID | 规则 | 检查内容 | 可自动修复 |
|---|---|---|---|
| T1 | `composer-prefix-missing` | 多作曲家 album 中 title 缺少 `Composer:` 前缀 | ⚠️ |
| T2 | `composer-prefix-superfluous` | 单作曲家 album 中 title 多余加了 `Composer:` 前缀 | ✅ (去掉) |
| T3 | `movement-number-missing` | Title 有乐章结构但没有 `N. Name` 格式 | ❌ |
| T4 | `composer-prefix-mismatch` | Title 的 `Composer:` 前缀和 album 的 composer 不一致 | ❌ |
| T5 | `composer-in-title-format` | Title 中 `C.P.E.Bach:` vs `Bach CPE:` 格式统一 | ✅ |

### C. Tag 字段级别

| ID | 规则 | 检查内容 | 可自动修复 |
|---|---|---|---|
| G1 | `composer-tag-format` | `©wrt` 中 `A.Arensky` → 应改为带生卒年全名 | ⚠️ 需映射表 |
| G2 | `composer-lifespan-spacing` | `(1811- 1886)` 空格不一致 → `(1811 - 1886)` | ✅ |
| G3 | `genre-anomaly` | 异常 genre 值（如 `1972`、`Light Music`） | ❌ |
| G4 | `artist-vs-album-performer` | `©ART` 与 album 名中的 performer 不一致 | ❌ |

### D. 交叉验证

| ID | 规则 | 检查内容 |
|---|---|---|
| X1 | `work-count-album-vs-title` | Album 声称的作品数和 title 实际作品数是否一致 |
| X2 | `work-name-album-vs-title` | Album 中的作品简称是否和 title 中的全称对应 |

---

## 五、实现架构建议

```
src/tag_muse/
├── snapshot.py       # 已有：导出/读取快照
├── cli.py            # 已有：CLI入口 (scan, export-tags, suggest)
├── rules.py          # 新增：规则定义 (Rule base class + 内置规则)
├── checker.py        # 新增：扫描快照、应用规则、生成诊断报告
├── fixer.py          # 新增：自动/交互式修复
└── composer_map.py   # 新增：composer名称映射表
```

### 核心数据流

```
snapshot.jsonl.gz
    │
    ▼
checker.py  ──按album聚合──▶ 对每个album运行rules ──▶ Issue[] 列表
    │
    ▼
fixer.py    ──读取Issue[]──▶ 生成修改计划 ──▶ 写回文件(via mutagen)
```

### Composer 映射表思路

从已整理的 5,842 张新格式 album 中自动提取映射：

- 新格式 album: `Bach JS: Organ Works` → 标准名: `Bach JS`
- Tag `©wrt`: `Johann Sebastian Bach (1685 - 1750)` → 全名
- 旧格式 album: `J.S.Bach Organ Works` → 待映射为 `Bach JS`
- Tag `©wrt` 旧格式: `J.S.Bach` → 待映射

可以通过 `©wrt` 全名 + album 新格式名 交叉建立映射表。

### 严重度体系

- **error**: 明确违反格式规则（如旧格式未迁移）
- **warning**: 可能有问题但需人工判断（如年份不一致）
- **info**: 纯信息提示（如"该 album 无年份"）

### 用户配置 (`tag-muse.toml` 或 `.tag-muse.yaml`)

```yaml
rules:
  composer-format-dots: error
  separator-ampersand: error
  year-missing: warning
  genre-anomaly: ignore       # 用户可关闭不关心的规则

composer_map:                  # 用户自定义补充映射
  "J.S.Bach": "Bach JS"
```