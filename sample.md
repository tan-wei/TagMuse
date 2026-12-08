# Sample 04：动态聚合、用户姓名函数与专辑上下文

> 历史样例报告：已停止 DSL 设计，当前需求与 Python 实现路线见 [requirements.md](requirements.md)。本文中的模拟结果不代表 Python 检查器已实现或全库通过。

状态：供审阅的设计样例，不是已实现或已全部确认的 DSL。

当前唯一规则示例文件：[sample.tagmuse](sample.tagmuse)。track 和 album 示例已合并，原有单独的 album 文件已移除。以下先说明当前设计，后面保留第三轮历史扫描记录；历史统计不是当前完整规则的执行结果。

## 同文件的分阶段执行

```text
字段读取与类型检查
  -> 姓名、标题、作品与附注提取
  -> track_check 检查并 emit track_info
  -> album_inputs 收集全部成员的 checked(track_info)
  -> album_program 动态生成作品部分
  -> album_name_check 核对每轨的 album
```

- 规则按结果依赖调度，不以文件行号决定执行顺序，不新增手写 `depends_on`。
- 候选 `checked(results.规则.产出)` 只提供已完成且通过该规则检查的产出；匹配失败、输入不可用、业务断言失败或前置检查受阻均不能算作通过。
- 普通解析值仍与检查状态区分；业务违规不自动抹掉合法原值，但本例 album 显式要求已通过的 track 结果。
- `album_inputs` 不过滤失败成员：任一成员不通过，整组收集不可用，依赖整组数据的 album 检查阻断，而不是拼出部分答案或报告通过。
- `checked` 是明确结果的门禁，不是全曲库所有检查的无差别屏障。`track_check` 汇总本例 album 所需的前置条件。
- 专辑成员 `members` 的稳定识别仍待设计，不能用待检查的 album 标签自证分组。本例不再写死目录、专辑名称或作品总数，亦不声称范围识别已实现。

## 用户定义姓名函数

采用用户提出的职责划分：少量例外修正命名用名，未配置者由用户函数计算，不要求逐人提供作曲家简称表。

```text
value_mapping composer_name_exceptions {
	"Jakob Ludwig Felix Mendelssohn-Bartholdy" => "Felix Mendelssohn"
}

fn abbreviate_composer(family: text, given_names: list<text>) -> text {
	match count(given_names) {
		0 => {
			return family
		}
		fallback => {
			let initials = [initial(name) for name in given_names]
			return family + " " + join(initials, "")
		}
	}
}
```

- 姓名例外只改变用于命名的局部结果，不覆盖原始 composer，也不改变按原始身份选择目录号体系的策略。
- 本例函数将全部 given names 的首字母连接，直接得到 `Bach JS`、`Mozart WA`，无需为两人配置例外。
- 函数是用户规则，不是 TagMuse 内置的姓名知识。用户可以改成首个名字、选定用名或其他明确策略。
- 本例也会得到 `Schubert FP`、`Handel GF`、`Debussy A`；不能为了迎合现有专辑标签而悄悄补映射。应先判断函数策略是否符合期望，再将确认后的不一致作为数据问题。
- `fn`、参数与返回类型、纯函数体、`return` 是本轮新增的候选语法。示例只要求不可变局部计算和已有 match/推导，不据此开放文件操作、共享状态或任意副作用。
- `lookup_or` 只在例外表缺少该键时采用写出的默认值，不能吞掉输入或依赖失败。
- 当前姓名拆解显式处理有限的姓氏前缀和四位生卒年格式，不声称适合所有文化或年代写法。`initial` 暂按首个 Unicode 码点、不改大小写进行模拟。

## 专辑内同姓才消歧

两个命名位置分开：专辑里使用 `Bach JS` 形式的显示名；曲目标题的作曲家前缀默认使用姓氏。

| 同一专辑的不同作曲家 | 预期曲目前缀 |
| --- | --- |
| 仅 Johann Sebastian Bach，出现很多首 | `Bach` |
| Johann Sebastian Bach 和 Wolfgang Amadeus Mozart | `Bach`、`Mozart` |
| Johann Sebastian Bach 和 Johann Christian Bach | `J.S.Bach`、`J.C.Bach` |

- 按专辑成员中不同的作曲家身份计数，不按曲目条数判断同名。具体“同名”的判据在本例是姓名规则产出的 family 相等。
- track 阶段仅提取姓氏式或首字母式候选前缀，不提前决定是否必须消歧；候选不等于已通过专辑上下文检查。
- `composer_prefix_context_check on album` 在成员齐备后，按 family 分组并调用用户的 `composer_track_prefix` 函数计算唯一应使用的前缀，检查实际标题，而非永远允许所有别名。
- 同姓消歧后仍有两个不同身份产生同一前缀时，明确断言失败，不擅自编号、合并身份或选一个。
- 本例多作曲家专辑要求曲目都有前缀；单作曲家专辑允许省略，有前缀时仍须符合上下文。该要求是样例策略，非语言内置默认。
- 数据流为 `track 提取候选 -> album 汇总 -> 上下文断言`，不让 track 解析依赖尚未生成的 album 结果，不产生循环。

## 动态聚合与检查

- 作品身份取自 composer、目录号及保留附注的 `edition_key`。作品展示名从标题结果生成，不维护逐部作品的专辑答案表；版本与改编来源仍独立保留。
- `max_named_composers = 3`、`max_listed_works = 6` 是用户命名策略示例，不是语言默认。超过阈值才使用 `Various Artists` 或同类作品缩写，底层身份关系不丢失。
- 同类概括采用实际作品组数量，如 `12 Quintets`；只有成功识别 32 个作品组才可能得到 `32 Piano Sonatas`，不能从既有 album 文本读取这个数字。
- 作品族从标题 pattern 推导，不拿待检查的 group 标签生成答案；未识别的族不自动分类。group 目前仅核对已识别体裁，不声称所有编制均已验证。
- 演奏者与年份来自全体成员；演奏者显式拆分、按首次出现顺序去重，年份显式去重排序。CD 后缀来自成员碟号和总碟数。
- album 文本仅在最终比较使用，不参与计算预期名称；成员范围与姓名显示例外不是专辑答案。

Mapping 中的演奏者拆分例子为：

```text
map performers <- "©ART"
	parse split "," trim " "
```

真实 `["Ivan Mozgovenko, Borodin Quartet"]` 得到 `["Ivan Mozgovenko", "Borodin Quartet"]`；`["Hermann Prey, Helmut Deutsch"]` 得到 `["Hermann Prey", "Helmut Deutsch"]`。这是单来源文本的显式拆分，不是将多个原始值自动合并，也不按空格拆乐团名称。逐人显示别名表已移除，但目前 `performer_album_name` 调用的 `performer_name` 仍未实现，不能声称已从 Artist 自动识别人或团体。

## 用 Group 约束演奏者角色

用户补充的方向：用 Group 编制帮助解释 Artist，而不是仅从名字猜测类型。独立乐器演奏者及独唱通常逐人列出；乐团可能仅列指挥或不列指挥；声乐作品还可能列一位或多位合唱指挥。Group 无法提供足够约束、Artist 无法对应或存在不能消除的歧义时，应报错，不保留未知类型并假称专辑简称已验证。

这需要区分作品编制、实际演出角色与 Artist 条目，不能直接比较乐器数量和名字数量。候选规则由用户声明，不是内置通用音乐知识库：

| 快照中的 Group | 实际 Artist | 可检验的约束 |
| --- | --- | --- |
| `Sonata (Piano)` | `Alfred Brendel` | 单一钢琴演奏者，对应个人 |
| `String Quartet (2 Violins, Viola and Cello)` | `Alban Berg Quartett` | 在允许团体代表整组弦乐的策略下，一个团体条目覆盖四个乐器声部；四位个人平铺是另一种允许形式 |
| `Solo Concerto (Piano and Orchestra)` | `Anastasia Injushina, Ralf Gothóni` | 在独奏者加指挥的策略下，两项均为个人；仅数量相等不能证明谁担任哪个角色 |
| `Stabat Mater (2 Choirs (SATB and SATB))` | `Sir David Willcocks` | 两个合唱团不必对应两个名字；策略需允许一位指挥负责两个团体 |
| `Sacred Cantatas (3 Voices, Mixed Chorus and Orchestra)` | `Dietrich Fischer-Dieskau, Edith Mathis, Karl Richter` | 若要求三位独唱另加一位指挥，此记录不符合该布局，不能为凑数把三声部改成两声部 |

拟议的数据流是 `Group 解析 -> 枚举允许的角色布局 -> Artist 与布局匹配 -> 检查覆盖完整性及歧义 -> 发布已检查的个人/团体结果 -> 专辑内姓名缩写`。样例现已加入有限的跨字段规则 `performer_group_check`，不是通用角色匹配引擎；`performer_name` 不再被视为一个凭名字就能回答的现成能力。

该规则通过 `checked(results.group_relation_check.group_info)` 消费 Group 解析结果，并检查 Artist：

- Piano、Cello 要求一位个人；Violin and Piano、Baritone and Piano 要求两位个人。
- 四重奏编制允许一个团体条目或四位平铺个人，分别输出 ensemble 或四个 person；不根据团体名字的英语后缀猜测。
- Orchestra、Mixed Chorus 允许零或一位指挥；两个合唱团允许零、一位共同指挥或两位分别指挥。仅检查该署名布局，不声称已识别每位指挥具体负责哪个团体。
- Piano and Orchestra 允许一位钢琴演奏者，或一位钢琴演奏者加一位指挥；不据 Artist 顺序断言谁是钢琴演奏者。
- `N Voices, Mixed Chorus and Orchestra` 目前明确采用全部 N 位独唱加一位共同指挥的策略，要求 N 为正且 Artist 数为 N+1。多位指挥、独唱兼任指挥及整部作品总编制不是这个分支的隐含变体，需要另写规则。
- 每个 Artist 条目必须非空；未支持的编制用显式失败分支拒绝，不落入普通名字猜测。缺失或无效字段仍是不可用输入，不当成零人；允许有效的空列表不意味着将缺失标签或空字符串隐式转换为该列表。
- 成功输出 `names`、与其顺序对齐的 `kinds` 和所采用的 `layout`。`track_check` 必须取得 checked 结果，才能发布 `performers`、`performer_kinds` 和 `performer_layout`；失败不能绕过门禁进入专辑聚合。
- Group 的类别部分限制为不含括号，避免将 `2 Choirs (SATB and SATB)` 的内层声部括号误当成体裁和编制的边界。样例未声称能处理任意带括号的类别名称。

这证明的是用户声明布局下的字段一致性及类型推断，不是外部身份事实。通用角色绑定、混合个人和团体条目的消歧，以及让专辑缩写函数消费这些已检查的类型结果，仍未完成。

- 一一对应应针对明确的演出署名角色；团体代表多个乐器声部、同一个人兼任乐团及合唱指挥，都必须在用户规则中显式允许，不能机械要求乐器与名字构成双射。
- 缺项、多项、无法判定个人或团体、以及多种会影响检查结果的角色分配都报错。禁止按人数偷偷补指挥、丢独唱、忽略多余 Artist，或从待检查的 album 反推答案。
- Group 只给出编制时，不一定给出 Artist 顺序。不能自动假定第一项是独奏、最后一项是指挥；需要明确的顺序约定或额外角色信息才能声称已完成具体角色绑定。同种角色的可互换排列无需制造虚假歧义。
- 多位合唱指挥、兼任演奏及指挥、团体署名、无指挥演出等布局需要明确规则，不能用一个普遍适用的 `+1` 表示指挥数量。
- 要先明确 Group 描述整部作品还是当前曲目。若是整部作品的总编制，不应自动要求每个乐章 Artist 都列出所有未登场的独唱；若采用逐轨完整列举策略，上表的三声部记录应报告不符合该策略。现有数据本身不足以证明是哪一种情况。
- 在角色和类型检查成功后，个人按姓氏及专辑内同姓情况缩写，保留 `von Karajan` 等姓氏前缀；团体保留原名。失败应通过 `checked` 阻断依赖的专辑名称检查，而不是销毁其他可用的解析值。
- 当前 DSL 的 `unknown => return name` 是上一轮保守显示占位，不能满足最新的严格检查方向；在补齐 Group 角色规则前，不将其作为可用的专辑校验流程。

乐章连续性例子在 `movement_continuity_check`：按碟号与轨号排序，再按作品与版本分组，检查重复及是否等于 `range(1, count(movement_numbers) + 1)`。候选 range 左闭右开，列表相等比较顺序；不能先按乐章号排序掩盖播放顺序错误。

此前已只读核对三个真实范围的 77 轨、15 个作品组，均从 1 起内部连续；这不是当前完整 DSL 流水线的执行报告。`[1, 2]` 通过也不能证明真实作品只有两个乐章。编号缺失或成员失败不能过滤成一个连续子列表；显式 `[excerpts]` 只在本例中豁免从 1 起连续，不自动豁免重复。

## 当前验证边界

本轮已模拟验证函数缩写、门德尔松例外、同人多轨不算重名、不同姓氏不消歧、同姓使用初字母，以及消歧后仍冲突时拒绝。单文件结构及 track 失败阻断整组收集也已有独立模拟。尚无解释器，不能称为 DSL 已执行或全库检查通过；被中断、没有返回结果的验证不计成功。

跨字段规则已用四组真实 Group/Artist 原文及构造输入模拟：四重奏团与四位个人、无指挥的有效空列表、两个合唱指挥、四位独唱加共同指挥均符合相应布局；钢琴人数过多、四重奏只列两人、三位独唱加指挥却仅列三个名字、空条目及未支持编制均被拒绝。首次模拟暴露嵌套括号切分歧义，补充类别守卫后同组检查通过。此为只读语义模拟和依赖引用检查，不是 DSL 解释器执行。

结果视图列表、`checked`、用户函数与辅助表达式、MP4 数组投影及成员范围仍待语言设计复审；新增聚合字段尚未补齐 ID3v2 映射。词作者、改编来源、改编者和版本已有提取例子，但不将某位词作者写成全库固定答案，也不验证外部音乐学事实。

## 第三轮历史记录

以下保留作曲家目录体系配置、当时的提取结构及扫描样本；凡提到“本轮”的旧统计均指第三轮，不代表当前函数策略与检查门禁下的结果。

## 用户配置，而非全局猜测

```text
catalogue_mapping composer_catalogues {
	"Johann Sebastian Bach (1685 - 1750)" => ["BWV "]
	"Wolfgang Amadeus Mozart (1756 - 1791)" => ["K.", "K⁶.", "Op."]
	"Antonio Lucio Vivaldi (1678 - 1741)" => ["Op.", "RV "]
}
```

- 以上是专用配置表的候选语法，不是新增任意字典或结构体类型；完整示例还配置海顿、李斯特、德彪西和丹齐。
- 原有 `mapping mp4/id3v2` 只从 `©wrt`/`TCOM` 读取逻辑 `composer`；新表按该字段精确选择用户允许的目录号前缀。标题中的 `Bach:` 或 `Mozart:` 不充当身份键，避免把同姓作曲家混为一人。
- `BWV ` 和 `RV ` 包含一个真实空格；`K.`、`K⁶.` 包含真实的点。不统一补点、去空格或改写目录号。
- 巴赫本例只允许 `BWV `，不是断言巴赫绝无其他编号。用户可以显式增加 `Op.`；莫扎特允许少量 `Op.` 也是表中明确作出的选择。
- 列表是允许的体系，不表示每首作品必须同时具备全部体系，也不是优先级或编号等价关系。并列编号仍按原顺序保留。
- 未配置作曲家、作曲家缺失或读取无效时，相关目录号识别不可计算，不自动使用通用正则或当成条件为假；不影响已就绪的独立整数乐章提取。
- 当前按快照里的完整作曲家文本精确配置，连生卒年也参与相等比较；这是明确但繁琐的样例策略，别名与稳定身份映射仍待设计，不做模糊归一化。

### catalogue_matches 的有限职责

候选谓词 `catalogue_matches(text, composer_catalogues, composer)` 根据上述表识别一段完整的目录号列表：

1. 查找作曲家配置；查不到是配置不可用，不返回 `false`。
2. 按精确的 `; ` 分隔，各项必须以该作曲家的一个允许前缀开头，且前缀后至少有一个字符。
3. 本轮项内不接受逗号、分号、括号或 ` - `，使来源作品括号及后续乐章段不会被吞入目录号。更复杂的编号另行设计。
4. 所有项满足才返回 `true`，否则返回 `false`。保留编号后缀原文，不验证数字、后缀字母、子编号或真实作品对应关系。

它不是语言内置的作曲家知识库；例如“维瓦尔第允许 RV、莫扎特不允许 BWV”的依据完全来自用户配置。体系内部更细的格式检查以后也应由用户按体系声明，不能恢复成全局统一正则。

本例仍是提取规则：配置已知但不匹配时，目录号层可保留原始作品文本，不代表未知体系已通过业务检查。是否要求必须提取编号、是否拒绝未允许体系，需要另加明确规则；未配置则不能悄悄落入此正常 fallback。

## 规则组织

按依赖串联五个独立规则，而不是把所有可选部分塞入一个巨大 pattern：

| 规则 | 输入 | 主要产出 |
| --- | --- | --- |
| `title_parse` | 原始逻辑标题 | 完整作品文本 `work_name`、乐章标题、可选的整数编号 |
| `composer_prefix_parse` | 完整作品文本 | 可选的 `composer_label`、去前缀的 `work_body` |
| `catalogue_parse` | 去前缀作品文本、逻辑作曲家、用户配置 | `catalogue_text`、`catalogue_numbers`、去目录号的 `work_body` |
| `tonality_parse` | 去目录号作品文本 | 可选的 `tonality`、`nickname`、去调性的 `work_body` |
| `instrumentation_parse` | 去调性作品文本 | 简化的 `work_name`、可选的 `instrumentation` |

原来的 `results.title_parse.title_info.work_name` 仍保留完整作品文本；例如最后提取的短名称位于 `results.instrumentation_parse.work_info.work_name`。各规则只发布自己的结果，不覆盖输入。

- 先提取末尾目录号，再处理调性和编制，因此编制中的逗号不会被简单拆成多个字段。
- 作曲家前缀由用户常量表限定，不按任意冒号切分，也不要求所有标题都带前缀；未列出的前缀保留在文本中。
- 调性通过用户常量表约束；该表只是命名取值，不代表调性拼写或音乐学有效性验证。作品别名分支放在简单调性分支之前。
- 编制作为完整文本保留，本轮不按逗号或 `and` 拆成乐器列表；多处 ` for ` 不擅自取第一处。
- 目录号作为文本列表保留，例如 `K⁶.417b`、`Hob.XVI: 50`、`LW.A179` 不转成整数，也不把不同体系编号合并或认作相等。

## 数据与检查方法

- 数据：工作区上一级的 `snapshot.jsonl.gz`，头记录版本为 1。
- 2026-10-28 只读扫描全部 84,800 条曲目：MP4 84,796 首，MP3 4 首。
- MP4 使用 `©nam`，MP3 使用 `TIT2`；读取到 84,803 个原始标题值。
- 通过临时 Python 分析模拟单值读取、候选切分和配置表谓词，没有执行 DSL，也没有实现解释器；本轮直接读取样例里的七项作曲家配置，未实现完整五层流水线的 DSL 执行。
- 本轮整数扫描口径为 ASCII 十进制数字，可带 `+` 或 `-`，不裁剪空白。字符范围尚待语言规范确定。
- 枚举每个精确的 ` - 整数. ` 位置，不使用贪婪或非贪婪正则替用户挑选切分。文本捕获是否允许空串仍待定，本轮唯一切分样本的两侧均非空，因此不影响这些样本的结论。

## 第一轮基线

以下保留扩充前的分类，便于比较；不是当前全部分支的结果，也不是音乐学意义上的解析正确率。

| 类别 | 曲目数 | 示例规则的预期处理 |
| --- | ---: | --- |
| 恰好一个标准编号切分位置 | 62,029 | 提取作品、编号、乐章标题 |
| 多个标准编号切分位置 | 1,212 | 单 pattern 存在多个合法切分，本轮报告歧义，不选第一个 |
| 没有标准编号位置，但含 ` - ` | 11,694 | fallback 原样保留，不声称已识别作品结构 |
| 没有标准编号位置，也不含 ` - ` | 9,862 | fallback 原样保留，不声称是非古典音乐 |
| 原始标题值不止一个 | 3 | `parse single` 输入失败，不进入 match |

62,029 个唯一切分样本的编号全部大于等于 1，作品和乐章标题均非空，因而通过样例分支的三个业务断言。其中 6,238 首在作品或乐章文本中还包含其他 ` - `；这说明不能直接按所有连字符分隔后取固定位置。

第一轮 21,556 首进入 fallback 仅表示未取得单乐章结构，不表示其命名规范通过检查。标题字段的非空断言仍独立执行。

## 本轮全量模拟

无整数编号分支要求作品侧不得包含 ` - `，目录号必须符合当前作曲家的用户配置。这样能处理李斯特整首奏鸣曲的速度描述，但不对所有带连字符的普通标题强行提取作品。多个候选切分仍报告歧义。

| 标题层互斥结果 | 曲目数 |
| --- | ---: |
| 整数编号分支 | 62,029 |
| 无整数编号分支 | 3,006 |
| 已有配置、未匹配而原样 fallback | 3,359 |
| 无整数编号且缺少作曲家配置，后续分支不可计算 | 15,191 |
| 整数编号分支内部歧义 | 1,212 |
| 原始多值读取失败 | 3 |
| 合计 | 84,800 |

下列统计针对目录号层，不与标题层相加，也不能当作所有业务检查通过的数量：

| 目录号层结果 | 曲目数 |
| --- | ---: |
| 按作曲家配置提取目录号文本 | 35,599 |
| 其中包含并列目录号 | 5,354 |
| 已知配置但未提取出目录号 | 457 |
| 已提取整数乐章，但作曲家配置缺失 | 28,979 |

提取数量不能与第二轮的通用正则结果直接比较为正确率提升或下降：本轮有意只配置七位作曲家，其余明确保留不可用状态。此前通用形状正则产生的 3,555 首断言违规已撤回，不能作为实际数据错误的依据。

已验证规则差异：巴赫的 `BWV 1053` 被允许而 `Op.1` 不被本例配置允许；莫扎特的 `K.421; K⁶.417b` 和 `Op.1` 被允许；维瓦尔第的 `Op.3 No.6; RV 356` 被允许而 `BWV 1053` 不被允许。后两类组合测试仅检验配置行为，不声称这些构造字符串都来自快照。

## 代表样本

### 有调性和目录编号

原始标题：

```text
Balletto No.1 in C Major, Op.3 No.1 - 1. Preludio: Largo
```

来自 `Albinoni T- 12 Balletti à tre Op.3 - Ensemble Benedetto Marcello (2006)/01.m4a`。

预期产出：

```text
display_title = "Balletto No.1 in C Major, Op.3 No.1 - 1. Preludio: Largo"
has_movement = true
work_name = "Balletto No.1 in C Major, Op.3 No.1"
movement_number = 1
movement_title = "Preludio: Largo"
```

以上仍是第一层产出。阿尔比诺尼未在本轮表中配置，目录号层不可计算，不能沿用第二轮通用正则给出的提取结果；用户需要先明确增加他的允许体系。

### 没有调性或目录编号

```text
da Palestrina: Missa Papae Marcelli - 1. Kyrie
```

第一层提取 `work_name = "da Palestrina: Missa Papae Marcelli"`、`movement_number = 1`、`movement_title = "Kyrie"`；前缀层再提取 `composer_label = "da Palestrina"`，作品正文为 `Missa Papae Marcelli`。此作曲家尚无目录号配置，本轮不擅自推断“无需编号”或让依赖该配置的规则继续执行；不将前缀擅自与作曲者标签合并。

### 巴赫与维瓦尔第：按身份选择体系

```text
J.S.Bach: Piano Concerto No.2 in E Major, BWV 1053 - 1. [Allegro]
Vivaldi: Violin Concerto in C Minor 'Il sospetto', RV 199 - 1. Allegro
```

真实快照验证分别提取 `["BWV 1053"]` 和 `["RV 199"]`，不需要编号中存在点。前缀简称 `J.S.Bach`、`Vivaldi` 尚未加入标题前缀表，保留在作品正文中不妨碍按逻辑作曲家标签选择目录号体系；两个配置的身份不来自标题。

### 作曲家前缀与目录号中的冒号

```text
Haydn: Piano Sonata No.60 in C Major, Hob.XVI: 50 - 1. Allegro
```

真实数据回归验证：作曲家前缀为 `Haydn`，短作品名为 `Piano Sonata No.60`，调性为 `C Major`，目录号列表为 `["Hob.XVI: 50"]`。目录号内部的冒号不成为作曲家前缀边界。这里不验证专辑是否确实包含多个作曲家。

### 莫扎特：作品别名与并列编号

```text
Mozart: String Quartet No.15 in D Minor 'Haydn Quartet No.2', K.421; K⁶.417b - 1. Allegro moderato
```

真实数据回归验证：

```text
composer_label = "Mozart"
work_name = "String Quartet No.15"
tonality = "D Minor"
nickname = "Haydn Quartet No.2"
catalogue_numbers = ["K.421", "K⁶.417b"]
movement_number = 1
movement_title = "Allegro moderato"
```

这些字段属于上表所示的不同规则产出，不是隐式合并出的新对象。

### 编制中的逗号与多个目录号

```text
Quintet for Oboe, Clarinet, Horn, Bassoon and Piano in D Minor, Op.41; P.275 - 1. Larghetto - Allegro
```

真实数据回归验证：

```text
work_name = "Quintet"
instrumentation = "Oboe, Clarinet, Horn, Bassoon and Piano"
tonality = "D Minor"
catalogue_numbers = ["Op.41", "P.275"]
movement_number = 1
movement_title = "Larghetto - Allegro"
```

编制里的逗号不拆成目录号，乐章标题里的 ` - Allegro` 也不丢弃。用户给出的 `Quintet for Oboe, Flute, Horn, Bassoon and Piano in E-flat Major` 属于同样的作品文本形状，编制不受上述具体乐器名单限制。

### 德彪西：作品名本身含逗号

```text
Images, 1ere série, L.110; L².105 - 1. Reflets dans l'eau
```

真实数据回归验证：短作品名为 `Images, 1ere série`，目录号列表为 `["L.110", "L².105"]`，不虚构调性。只有满足目录号守卫的末尾部分才被拆出，不能直接使用第一个逗号。

### 李斯特：无整数乐章编号与长速度描述

```text
Piano Sonata in B Minor, S.178; LW.A179 - Lento assai - Allegro energico - Grandioso - Recitativo - Andante sostenuto - Allegro energico
```

真实数据回归验证：短作品名为 `Piano Sonata`，调性为 `B Minor`，目录号列表为 `["S.178", "LW.A179"]`；速度描述整体作为 `movement_title` 保留，`movement_number` 缺失，不补成 1，也不因多个速度词推断乐章数。

### 不能假装是同一种结构

以下均来自快照，不是生成的异常测试数据：

```text
Brahms F.A.E Sonata in C Minor, WoO.2 - Scherzo
Mozart Violin Sonata No.21 in E Minor, K.304 - 1.Allegro
Piano Trio No.2 in F Minor, Op.73 - 4a. Tema: Allegro non troppo
Concerto No.11 for Oboe, Strings and Basso Continuo in B-flat Major, Op.9 No.11- 1. Allegro
```

分别涉及无编号、编号后无空格、带字母编号、分隔符前缺空格。本轮莫扎特已配置，可保留第二种的作品侧和描述侧，但不把 `1.Allegro` 虚报成已解析的整数编号。其余作曲家尚未配置，无整数编号分支不可计算，不能继续沿用第二轮的匹配或 fallback 结论。后续应在用户配置明确后增加更具体的编号模式。

### 一首音轨含多个编号段

```text
Concerto No.1 for 2 Violins, 2 Violas, Cello and Basso Continuo in B-flat Major (No.1 from 12 Concerti à cinque, Op.5), Op.5 No.1 - 1. Allegro - 2. Adagio - 3. Allegro
```

来自 `Albinoni T- 12 Concerti à cinque Op.5 - I Musici (1981)/01.m4a`。三个位置都能满足单乐章 pattern：后面的编号段可能被文本捕获吞入作品或乐章标题。第一成功的分支顺序不能解决同一分支内部的切分歧义。本轮不发布一个伪造的单乐章结果，也不把 1,212 首多位置样本全部断言为三个乐章。

## 供审阅的设计边界

- Mapping、`parse single`、必填文本、局部捕获、整数类型捕获、分支断言、`emit`、命名结果及显式 fallback 的方向已有讨论依据。
- `rule title_parse on track` 的范围声明，以及 `fallback => { ... }` 的具体拼写是本样例提案，尚非完整语法定案。
- 新增 `catalogue_mapping` 专用表和 `catalogue_matches` 谓词均为提案；需求方向是由用户按作曲家配置，具体关键字、表复用和体系内部格式声明尚未定稿。
- 无整数编号分支用 `work + ", " + catalogues` 重组精确捕获的作品文本；文本连接的具体表达式语法仍是样例提案，不裁剪或规范化原文。
- 新增 `pattern when 条件 => { ... }` 匹配守卫提案：先枚举结构和类型可匹配的候选，再由守卫筛选；无合格候选才尝试下一个分支，多个合格候选仍是歧义。守卫中的 `in`、全文 `matches` 和布尔 `and` 都只用于纯条件，不修改输入；条件无法计算不能当作 `false`。
- 守卫与分支内 `assert` 明确区分：例如调性是否在命名表内可决定该 pattern 是否适用；命中后编号小于 1 则是业务违规，不回退。
- 新增纯表达式 `split(text, "; ")` 提案：按精确字符串分隔，返回有序 `list<text>`，不裁剪、不排序、不去重。沿用已有显式拆分方向；空输入和非法空元素的完整契约仍需统一，本轮守卫匹配的列表不存在空字符串项，不依赖该未定细节。
- 直接对捕获或局部变量使用 `matches`，以及正则中的负向前瞻，属于本例待审表达式细节；模拟采用 Python `re.fullmatch`，不据此定案 DSL 正则引擎。
- 本轮采用“同一 pattern 多个合法切分则报告歧义，并阻止 fallback 掩盖该问题”的模拟策略；正式诊断及歧义是否终止整个 match 仍待审阅。
- 命中结构分支后，业务断言失败不触发 fallback；`emit` 不代表断言通过。
- fallback 中 `has_movement = false` 仅指本规则未提取出乐章信息，不是音轨事实上没有乐章。两个结构分支产出 `work_name` 和 `movement_title`，只有整数编号分支产出 `movement_number`；fallback 不补这些字段。
- 后续规则所依赖的作品文本缺失或不可用时，不用 fallback 将上游失败改写成成功；不得把本轮统计中其他层的提取数量当作最终检查通过数量。
- 不根据标题形状自动划分 Classical/Pop，也不默认要求所有古典标题都有编号。

## 后续规则方向

后续可以逐渐增加更具体的无空格或带字母编号模式、单轨多乐章的列表产出、其他目录号形状、括号中的改编来源和编制歧义处理；跨曲目检查应等待这些输出边界明确后再接入。