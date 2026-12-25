# Presearch 2.4.1
Python 3.10+ 标准库。只运行 bench.py。已有 pool01 无需复制或重新准备，不要把旧代码覆盖到这里。仅处理获准发给 OpenRouter 的数据。只用一个进程。

## 2.4.1 首题重复引文恢复

v2 首题如已报 ambiguous quote，保留原目录。从仓库执行以下离线命令，显示歧义引文、出现序号、坐标和上下文。不要在公开场合粘贴原文。

    $cal = "D:\code\multi_annotator_2.3.0\calibration"
    py bench.py multi $cal --recover-first

可选追加 --send --stop-usd 1，仅请求 B 在候选位置中消歧并复核，可能产生费用。与普通 B 复核的提示不同，须单独记录。无法确认的保留 review。恢复结果写在原版本目录下 recovery 子目录，首次恢复后同命令重读，不改变原标注或覆盖旧结果。普通 --compare-first 仍读原记录。--probe 用法相同。

## 2.4 首题配对检查

默认 multi 仍用旧版。--compare-first 只检查第一题，必须有同一校准集的 verified_draft 旧版结果。它复用旧需求，锁定首题，绝不顺延到第二题。--probe 可重复指定独立选区，单次多个区间用逗号分隔，坐标为 Unicode 字符左闭右开。仅在本地检查，绝不传给模型。探针适用于相应题目，不可跨题套用。

    $cal = "D:\code\multi_annotator_2.3.0\calibration"
    py bench.py multi $cal --compare-first

如允许付费，追加 --send --stop-usd 1。只在未缓存时请求新抽取与六维复核。已有结果仅显示，不会重试。新结果保存在独立版本目录。--v2 可用相同候选版本跑后续题。注意 review 也会被跳过，需单独检查。

quote 为核心区间，context_span 仅提供左右各最多60字符的阅读窗口，评测不要求保留窗口。重复引用可按从1开始的 occurrence 定位。covered 列出选区完整覆盖的需求 ID。路径数、长度及同篇替代情况只作诊断，不能单独用于选择优胜版本。六维全部通过仍然是候选标注。开发用探针需配合独立样本与反例，禁止据单题提升自动扩量。

## 多篇标注校准

数据和调用记录在本机保存。仓库不包含校准集。已有 2.3.0 解压目录的用户可以从仓库直接指向原 calibration 目录，保留 tasks.jsonl、annotations 和缓存。请按实际位置修改路径。

    $cal = "D:\code\multi_annotator_2.3.0\calibration"
    py bench.py --version
    py bench.py multi $cal

上面只检查进度。首次需要准备含 id、question、docs（每篇有 id 和 text）的 tasks.jsonl。确认数据允许外发并接受计费后，可选运行以下命令。

    py bench.py multi $cal --send --count 1 --stop-usd 1

每次从未处理任务中取下一题。费用为本次会话美元软停止线，最后一次请求可能超出。A 先根据问题列需求，再对正文抽取可替代的证据组合。B 查看提案并复核。verified_draft 仍需人工验收。遇 review 本批停止，下次将跳过已有记录，请先检查原因。结果按版本指纹放在 calibration 下的 annotations 目录。不要提交网页、问题、密钥或运行结果。

## 已有项目
在新版源码目录的 PowerShell 中运行，按实际情况修改旧池路径。

    $pool = "..\pool01"
    py bench.py inspect $pool --task YOUR_TASK_ID

inspect 离线只读。自动查找 pool01 下 openrouter_*/cache。key_count 显示需求和关键命题数量，原始标注留在旧缓存中。若出现 next uncached B plan 且希望继续付费，仅继续该题可用

    py bench.py run $pool --task YOUR_TASK_ID --stop-usd 1

显式 run 才会发送未缓存的请求。提示输入 Key 或使用环境变量 OPENROUTER_API_KEY。--stop-usd 为单次启动的软限额，每次发请求前检查，可能超出一次请求费用。按未处理顺序每次最多尝试 5 题的示例

    py bench.py run $pool --count 5 --stop-usd 2

run 遇到数量不匹配会写 review 并跳过该题，单次累计两次校验异常暂停。旧目录已有结果及 review 默认不重复处理。inspect 可复查原题。旧 usage 有账单但无匹配缓存时阻止再付费。网络中断后保留 .pending，核对费用及 responses 后再人工处理。不要删旧目录或同时用两版跑同一池。缓存只包含模型响应，不含密钥，须同原始数据一样保护。

## 新建与维护
    py bench.py prepare result.jsonl newpool
    py -m unittest
    py bench.py --version

2.0.1 增加了离线 key_count 诊断。facts=0 表示抽取数组为空。unknown 表示类别不在约定内，missing 表示类别缺失或不可用。大小写和首尾空白归一化后仍需仲裁。未修改请求模板，已付费缓存按请求字节匹配。校验规则改变会生成新结果目录，旧结果仍在原处。重新运行前先 inspect。不要把业务数据、模型响应、运行日志或密钥提交到代码仓库。
改行为时同步更新 RELEASE，改口径时改 SCHEMA 并增加测试。数据文件摘要、标注协议、模型和提示词决定 annotations 下的实验子目录。每个实验有 manifest，每条新增结果记录发布版本。缓存键只看请求字节。旧版账单无请求哈希，所以更改提示词后对已收费的旧步骤会保守阻止新调用。
本版保留一需求一 key 的标注协议。数量不一致需复核，穿插辅助命题会保序分组并标记仲裁。candidate 仅为候选。双模型复核不能替代独立人工审查。

## 2.0.2 离线复核新类型

    py bench.py inspect $pool --task YOUR_TASK_ID --details

仅在本地受信任终端使用。显示需求、原始 kind、命题和风险说明，可能含敏感内容。fact 行按原返回顺序编号，不代表与需求一一对应。spans 中 unique 表示片段在指定文档里可唯一定位，不能证明它支持命题。缺证或冲突属于证据状态。新角色需结合命题与风险说明判断，不能因数量吻合就自动转为 key。本功能不改缓存、标签或分数。

## 2.1.0 公开检索采集

仅对允许发给 Tavily 的公开检索题使用。UTF-8 JSONL 每行示例

    {"id":"q1","query":"原问题","search_queries":["可选检索词一","可选检索词二"]}

缺省只搜原问题。可附至多四条改写，顺序去重。不会调用标注模型或自动生成改写。建议将输入和输出放在仓库外。PowerShell 示例

    py bench.py collect ..\queries_zh100.jsonl ..\tavily_pool
    notepad ..\tavily_pool\pilot_review.txt

在隐藏提示中输入新密钥，多把获准共用同一套餐的密钥用英文逗号隔开。也可通过本地秘密管理器向进程注入 TAVILY_API_KEYS 或 TAVILY_API_KEY。不要写入命令行或 Git。先关闭后台按量付费并避免其他进程共享余额，程序无法保证服务端计费同步。每次搜索前查询 /usage，仅单 Key 上限耗尽时换下一个，同一套餐余额用完就暂停。状态码 432 可能来自工作区、套餐或 Key，无法确认时不切。网络异常或 HTTP 错误导致 .pending 时先核实后台是否扣费，确认可重试后仅移除对应标记。程序不自动重发状态不明的请求。

默认 basic、每路至多 10 条、固定种子抽取前 5 题。pilot_review.txt 显示每篇前 350 字，pilot.jsonl 含完整已获取正文。检查语言、相关性、正文缺失和截断、是否有互补或重复来源、单篇是否已足够。正文缺失不以摘要顶替，相同正文去重但保留来源链接。确认整批检索设置后，把打印出的复核码替换到下行。若要更改输入或配置，使用新目录。

    py bench.py collect ..\queries_zh100.jsonl ..\tavily_pool --approve CODE --max-searches 100

单进程。每次最多 100 次新搜索，达到上限或额度恢复后重复首条命令续跑，无需再次批准。中间结果只写本地 cache，最终至少两段不同正文的任务写入 tasks.jsonl，其余写入 excluded.jsonl。正文不同不保证来源独立。复核仅决定是否继续采集，不会把样本自动当作金标。长正文在后续标注前需另估上下文容量和费用。

## 2.2.0 冻结检索组离线审计

    py bench.py audit-agent AGENT.zip --exclude SINGLE.zip

只读取本地 ZIP，输出聚合统计，--exclude 为可选的对照包，只计重叠，不改数据。按根问题、调用顺序、原调用 ID、分支与阶段匹配 search_calls，在同次调用内合并规范化后相同的检索词，不跨调用合并。calls 含失败，直方图仅覆盖至少一个成功非空查询的匹配调用。若每次只记录一条 query，需要核对同批并发组标识，不可据此断言没有跨查询重复。
exact_url 按去除两端空白后的 URL，normalized_body 按规范化正文计算。先在每个查询内去重，再对至少两个不同检索词有该类数据的调用，累计 duplicate_pairs（各路集合大小之和减并集大小）和 query_item_pairs（各路集合大小之和）。两者之比是可去重条目比例，非语义冗余或 Token 节省率。roots_with_multi_query_multi_body_call 要求至少两个不同检索词都有正文、组内至少两种正文。对照统计按根问题 ID 计数，不排除近重复和模型预训练泄漏。检索快照可能为重跑结果，不保证等于当时模型所见。
