# TagMuse：需求与 Python 实现路线

## 当前决定

- 2026-10-28 起停止独立 DSL 的设计与实现，采用普通 Python 函数、类型和测试。
- 本文件是当前需求与实现路线的统一入口。`todo.md`、`sample.md`、`sample.tagmuse`、`temp.md` 保留为历史讨论和样例，不再作为当前语言规范。
- 不实现 DSL 解析器、解释器、语法版本或对任意 Python 程序的依赖推断。移除仅为 DSL 引入、且无代码使用的 lark。
- Python 规则是可信本地代码，不是可安全执行的外部数据。程序错误不能被统一吞成标签检查失败。
- 保留业务语义，不保留 DSL 对 Python 数据结构、循环、枚举或自定义类型的限制。不要用装饰器重新制造一门语言。

## 目标与范围

1. 只读扫描音乐文件或已导出的快照，检查标签和跨字段一致性。
2. 逐轨提取作品、人员及录音信息，再由完整成员结果推导专辑预期信息。
3. 产生有依据的诊断和建议，不修改音频文件，不自动修正拼写、去重身份或覆盖标签。
4. 使用真实数据和构造反例验证每个能力；解析覆盖率不等于业务检查通过率。

不以音乐知识库、外部发行信息、远程人员识别服务为必要输入。外部录音事实和真实作品完整乐章数不在当前能力范围。

## 输入与字段

现有 gzip JSON Lines 快照版本 1 保持兼容；保留相对路径、格式、原始标签及逐文件读取错误。Mutagen 的原生列表结构不可丢失。

| 逻辑字段 | MP4 来源 | ID3v2 来源或状态 |
| --- | --- | --- |
| title | ©nam | TIT2 |
| composer | ©wrt | TCOM |
| album | ©alb | TALB |
| grouping | ©grp | TIT1 |
| performers | ©ART | TPE1 |
| recording_year | ©day | TDRC |
| album_artist | aART | TPE2 |
| track_number / track_total | trkn 的首项、两个整数 | TRCK 的 number/total |
| disc_number / disc_total | disk 的首项、两个整数 | TPOS 的 number/total |

- 格式适配与业务检查分离，映射由普通 Python 配置声明，不散落在规则中。
- 每个逻辑字段显式选择一个来源，不隐式 fallback、合并、排序或类型转换。
- 单值文本要求原始列表恰好含一个文本；多个原生值不能当成一个成功的单值。
- Artist 的逗号拆分是用户选择的解析策略，显式 trim 普通空格；不默认合并多个原始值。含逗号的人名、团体名称及引号/转义仍需专门设计。
- 缺失、无效、合法空字符串、合法空列表必须区分。required 只要求存在，非空另查；optional 不表示输入无效可以忽略；deny 是明确禁止存在。
- 文本、整数、布尔、列表及精度保留的日期需求继续有效；Python 实现可采用标准类型及不可变记录。不要隐式 trim、忽略大小写、去重或近似相等。

## 执行与失败语义

- 解析结果和检查结论分开：业务断言失败不销毁有效解析值。
- 消费方可明确要求输入检查成功，不能将“已运行”当成“已通过”。
- `Field` 区分 present/missing/invalid；`Result` 区分 passed/failed/blocked，并保留值与诊断。未运行不等于成功。
- 聚合保留全部成员及失败状态，不丢掉失败成员后输出貌似完整的专辑结果。
- 只阻断实际依赖的计算；独立检查继续运行，避免每个后续规则重复报同一个根因。
- 每个曲目、作品组和专辑的结果隔离；共享结果采用不可变记录及 tuple 等结构，不提供可任意修改的全局结果池。
- 第一版使用显式函数调用和流水线。以后仅在真实需要时引入有限任务图，不分析任意 Python 函数自动推断依赖。
- 匹配分支有优先级，但一个分支中的业务失败不触发下一个分支；单个模式的多个有效切分应报告歧义，不靠贪婪或 fallback 掩盖。
- 诊断需要携带文件/专辑定位、稳定检查标识、字段或解析阶段、原始值和可解释的原因。可预期数据错误与 Python 程序异常分开。

## 曲目与作品解析

### 标题层次

- 提取 `作品 - 整数. 乐章名`，乐章号为正整数。
- 保留未编号的乐章描述，不伪造编号；未结构化标题可保留原始显示值，但不冒充作品结构解析成功。
- 分层识别作曲家前缀、作品名、调性、昵称、编制、目录号及附注；必要信息不可用时不继续生成假定值。
- 词作者、改编来源、改编者、版本与摘录标记独立保留。版本、改编和原始附注参与作品身份，不能误合并。
- 已支持平衡括号下的多个独立附注及 arranged from/after/for；重复同类附注拒绝覆盖。特殊标点、其他摘录写法及弯引号仍待扩展，多个乐章切分点明确报歧义。

### 目录号

- 用户按作曲家配置允许的目录号体系和字面前缀，例如 BWV、RV、K.、Hob.，不使用一个全局数字正则决定所有体系。
- 未配置作曲家的体系是配置不可用，不默认允许，也不静默换成通用猜测。
- 并列目录号保留顺序；样例采用精确的 `; ` 分隔。前缀识别不等于真实音乐学对应关系已验证。

### 姓名与身份

- 作曲家原始身份与展示简称分开；少数例外由用户声明，普通缩写用 Python 函数生成。
- 示例专辑简称：Bach JS、Mozart WA；选取哪些 given names 是用户策略。Franz Peter Schubert 按全部首字母会得到 Schubert FP，不能为了贴合现有标签偷偷丢名字。
- 曲目作曲家前缀默认用姓，只有同一专辑内不同身份同姓才使用 J.S.Bach、J.C.Bach；同人多轨不算同姓冲突。
- 演奏者个人优先显示姓氏，同专辑同姓则点分首字母；保留 von Karajan 等姓氏前缀。团体必须保留全名。
- 消歧后仍冲突就报错，不编号、合并或任取一个。近似拼写不合并；真实 Schnabel/Schanbel、Berin/Berlin 差异不得自动修正。
- 多语言姓名、复姓、头衔、别名与稳定人员身份仍是开放问题，不把“最后一个单词必为姓”作为普适事实。

## Group 与 Artist 的跨字段约束

### 组合解析，不枚举完整搭配

快照只读统计：1,804 种不同的单值文本 Group；符合 `体裁 (编制)` 形式的部分包含 328 种体裁和 877 种编制，另有 69 种 Group 不符合该形式。

- 用户维护原子词表及分类：instrument、voice、collective，以及明确的复数/拼写变体。
- 组合语法处理正整数数量、逗号、and、Oxford comma 和括号；不对每一种乐器组合写分支。
- `2 Violins, Viola and Cello` 表示 Violin×2、Viola×1、Cello×1。
- `5 Voices, 2 Mixed Choruses and Orchestra` 表示 Voice×5、Mixed Chorus×2、Orchestra×1。
- 声部注释 `2 Choirs (SATB and SATB)` 不变成八位独唱；数量与两份合唱分配需要一致。
- 已声明的键盘 Four Hands 表示两位演奏者，而非一件乐器就一人。
- 未知原子、未知修饰、非正数量、不平衡括号和空项均显式失败；任何一项失败不返回剩余成功项。
- 数量保留为整数，不因一个大数量就分配同样巨大的重复列表；保留原始输入供诊断。

### 类型匹配与署名策略

- 单个乐器及独唱通常逐人列举；集体可能不署名指挥、署名共同指挥或分别署名指挥。具体上下界需要显式策略，不能固定为声乐人数加一。
- 可选策略允许把一组器乐演奏者统一署名为一个团体。默认不凭空开启该推断；启用后也不对每种二重奏/四重奏分别写规则。
- 四个弦乐单位对应一个 Artist 可以按该策略推断为团体，对应四个 Artist 为个人平铺；两项不匹配。
- 若可能同时为 person/ensemble 或 ensemble/person，不能假定 Artist 顺序，必须报歧义或依靠额外明确的角色约束。
- 多个具体角色分配若产生相同类型，不应冒充已完成具体角色绑定。人数和类型匹配不证明真实人物身份或乐器能力。
- 一个指挥兼任多个集体、个人兼任演奏及指挥、部分乐器组成子团体、多个团体混合署名等仍需策略，不能仅按人数凑齐。
- 必须区分 Group 描述整部作品还是当前轨；不能自动要求每个乐章列出所有未登场独唱。
- 类型不确定或对应失败阻断依赖的简称检查，不使用“未知原样返回”掩盖问题。

历史 DSL 的 40 个原子及别名在只读模拟中可解析 604/877 种编制，涉及 73,811 轨。这只是旧样例的解析覆盖统计，既非新 Python 实现的结果，也非 Artist 或专辑检查通过率。

## 专辑与乐章检查

- 先处理成员曲目，再要求全部成员通过门禁。默认由相对路径的父目录发现成员，合并 CD/Disc 子目录与 ` (CD n)` 目录后缀；CLI 可关闭合并，Python API 可传入分组函数。分组范围依赖库的目录约定，绝不依据 album 标签自证正确。
- 显式按碟号、轨号稳定排序；检查正整数、碟号范围、成员碟数与声明总数的一致性。缺失排序键不跳过或补默认值。
- 作品按作曲家身份、目录号及版本/改编信息分组，不靠近似名称合并；分组保留首次出现顺序。
- 演奏者从全体成员汇总，按原始身份和出现顺序去重；年份显式去重排序。不要用展示简称去重身份。
- 预期专辑名由实际作品标签、作曲家简称、演奏者、年份及碟信息动态生成；现有 album 只用于最终比较。
- 多作曲家/多作品概括阈值及 Various Artists 等文本是用户策略，不是固定专辑清单；作品数量运行时计算。
- 检查乐章号重复和按播放顺序是否从 1 起连续，不能按乐章号重排掩盖错误。
- 显式 excerpts 可按策略豁免从 1 起连续，不自动豁免重复。内部连续不证明真实作品的预期乐章总数齐全。

## 当前实现

- 已移除 lark；快照导出、读取与原有 CLI 统计模式保持兼容。
- `metadata.py`：显式 MP4/ID3 格式映射、单值与位置结构、字段状态、required/optional/deny 工具及保留精度的日期解析。映射可通过 `Policy.mappings` 贯通整个流水线。
- `classical.py`：标题层次、配置目录前缀、调性、昵称、编制、组合附注、词作者、改编来源/目标、版本、摘录与作品分类；姓名保留身份，支持常见头衔、姓氏前缀及近似生卒年。
- `scoring.py`：编制原子组合、数量、合唱分配、四手联弹、器乐团体署名、指定器乐子组与显式类型提示。
- `audit.py`：独立轨级阶段、失败值保留、完整成员门禁、作品分组、碟轨位置、播放序列、同姓消歧及动态专辑预期值；提供可 JSON 序列化报告。
- CLI：`scan --source SNAPSHOT --audit`；支持 JSON、逐轨详情、诊断数量限制、分组范围及显式可信 Python 配置。
- 逐步加入真实六轨原始标签、完整八轨 Brahms/Mozart 专辑、24 轨 Winterreise、真实组合附注及歧义标题，同时用构造反例覆盖失败分支。当前完整测试为 96 项。

这里的 `Policy()` 是一个有限的、可覆盖的古典库示例策略，并非通用事实：它显式启用了器乐团体署名、弦乐子组和可配置的团体名称提示。底层 `match_performers` 默认不启用器乐团体替代署名。目录号目前验证所配置的字面前缀及分隔结构，不验证音乐学上的编号对应。

直接目录审计与 `suggest` 仍为占位入口；目前先导出快照再审计。自动修复、全语言姓名识别、作品真实完整乐章数和外部录音事实不属于已实现能力。

## 编制 API

`src/tag_muse/scoring.py` 提供普通 Python API：

- `parse_instrumentation` 接收编制文本、原子分类、可选别名及键盘/合唱原子集合，返回不可变的 `ScoringPart` 元组。每项保留 canonical atom、kind、count 和原始词项 source。
- `match_performers` 接收解析结果和已拆分 Artist，返回不可变的 `PerformerAssignment`，包含原名、与原名对齐的类型和该策略推断的指挥数量。
- 署名参数明确提供 `min_conductors`、`max_conductors` 以及默认关闭的 `allow_instrumental_ensemble_credit`。指挥上界也不超过当前集体单位数。
- `ScoringError.code` 区分未知原子、非法数量、语法错误、合唱分配错误、缺少编制、空人员项、人数不匹配和类型歧义。配置错误使用普通 ValueError，错误地传入未拆分字符串使用 TypeError，不吞成数据检查失败。
- 首批模块不内置音乐词表；调用者通过普通 Python 数据和函数选择本地库的规则。没有新增第三方依赖。

```python
from tag_muse.scoring import PartKind, match_performers, parse_instrumentation

kinds: dict[str, PartKind] = {
    "Violin": "instrument",
    "Viola": "instrument",
    "Cello": "instrument",
}
parts = parse_instrumentation(
    "2 Violins, Viola and Cello",
    kinds=kinds,
    aliases={"Violins": "Violin"},
)
assignment = match_performers(
    parts,
    ["Alban Berg Quartett"],
    allow_instrumental_ensemble_credit=True,
)
print(assignment.kinds)  # ('ensemble',)
```

`uv run pytest -q tests/test_scoring.py` 验证该模块；完整轨级流水线负责提取 Group 外层与原始标签字段。数量匹配仍不是人员身份识别。

## 扫描与 Python 配置

```bash
uv run tag-muse scan --source ../snapshot.jsonl.gz --audit
uv run tag-muse scan --source ../snapshot.jsonl.gz --audit --json --details
uv run tag-muse scan --source ../snapshot.jsonl.gz --audit --config local_rules.py
uv run tag-muse scan --source ../snapshot.jsonl.gz --audit --album-scope directory
```

- 不加 `--audit` 时维持原来的快照数量统计；审计目前要求 `--source`。
- 文本默认展示最多 20 条诊断，优先实际失败，再展示 blocked；`--max-diagnostics 0` 只看汇总。
- JSON 包含完整诊断、专辑成员、各检查状态、推导节目与预期专辑名；`--details` 增加轨级结构。JSON 模式不混入进度条。
- 退出码：0 为结果全部通过，1 为存在失败/阻断，2 为参数、输入或配置值错误。用户 Python 函数中的程序错误不会转为标签诊断。
- 配置文件显式执行为可信本地代码，必须定义 `policy`；不会自动搜索并执行库目录中的文件。

例如下列 Python 配置对所有作曲家统一使用第一个 given name 的首字母，而不是列出专辑答案或按人名补丁：

```python
from dataclasses import replace
from tag_muse.classical import Person, Policy


def composer_name(person: Person) -> str:
    suffix = " " + person.given_names[0][0] if person.given_names else ""
    return person.family + suffix


policy = replace(Policy(), abbreviate_composer=composer_name)
```

不配置该函数时仍使用全部 given names 首字母。`composer_prefix(person, distinguish)` 和 `performer_label(person, distinguish)` 也可替换为用户函数。目录体系、字段映射、原子别名、ensemble pools、人员类型覆盖和概括阈值均为普通 Python 数据，不新增规则语法。未配置的作曲家不会使用全局通用目录正则；用户可对明确无需目录号的身份配置空前缀元组，并显式关闭 `require_catalogues`。

## 全库实跑与限制

已通过实际 CLI 对 84,800 轨快照进行完整审计，按默认目录约定得到 3,712 个专辑组。最终示例策略下，38,002 轨通过轨级门禁，64 个专辑全部检查通过；产生 77,714 条失败诊断与 66,424 条阻断诊断。一次对象可有多条诊断，诊断数不是不合格文件数。统计必须连同当前策略解释，不能视为库的客观错误率；大量记录的作曲家目录体系尚未配置，另有 Group 缺少编制、Artist 人数/类型歧义及专辑命名策略不一致。

真实八轨 Brahms/Mozart 专辑已完整通过；24 轨 Winterreise 的轨级门禁、碟轨位置及乐章连续性通过，默认预期 `Schubert FP` 与现有 `Schubert F` 的差异如实报告。测试不按现有 album 倒推预期，也不会为了提高通过率偷偷修改姓名策略或增加模糊合并。

裸 `Solo Piano` 等未声明编制的 Group、不在原子词表中的名称、部分声乐当前轨与整部作品署名差异、复杂人员兼任及某些历史标题写法仍会失败或阻断。这些需要用户策略或新增有依据的解析，不应自动凑人数或返回未知原文冒充类型已确定。