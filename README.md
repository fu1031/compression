# Presearch 2.0.2
Python 3.10+ 标准库。只运行 bench.py。已有 pool01 无需复制或重新准备，不要把旧代码覆盖到这里。仅处理获准发给 OpenRouter 的数据。只用一个进程。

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
