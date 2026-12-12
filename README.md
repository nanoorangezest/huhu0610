# RoadSignal · Reddit 汽车感知价值研究台

RoadSignal 把一次 Reddit 搜索变成可复查的研究任务。输入 1–3 个车型、品牌或配件关键词，选择 Safari 或 Reddit OAuth，即可获取最多 25 篇帖子，每篇保存最多 200 条评论。仪表板提供车型、品牌、配件、原始关键词和主题视图。

## 在本机启动

需要 Python 3.11 或以上版本和 [uv](https://docs.astral.sh/uv/)。Safari 采集需要 macOS 上的 Safari。离线示例可在其他受支持的平台上运行。

下载源码后，在包含 `pyproject.toml` 的文件夹打开终端，运行以下命令。

```bash
uv sync --locked
uv run --locked reddit-collector serve --port 8000
```

服务启动后，打开 [RoadSignal 本地网页](http://127.0.0.1:8000/)。可点击网页上的「查看示例」，用三个虚构帖子和十二条虚构评论试用图表、实体筛选、证据定位及导出功能。示例直接在本机生成。

## 使用已登录的 Safari

1. 在 Mac 的 Safari 手动登录 Reddit，保持一个 Safari 窗口打开。
2. 回到 RoadSignal，选择「Safari 已登录标签页」，输入关键词并开始采集。RoadSignal 会创建或复用一个带 `#roadsignal` 标记的专用标签页。可指定一个社区，留空时按顺序搜索 r/cars、r/whatcarshouldIbuy、r/electricvehicles，达到帖子上限后停止。
3. 首次使用时，macOS 可能询问是否允许启动 RoadSignal 的应用控制 Safari。可在「系统设置 → 隐私与安全性 → 自动化」查看权限。

AppleScript 在后台读取专用标签页的网页内容。Safari 模式使用浏览器现有登录态，无需在 RoadSignal 输入密码或 OAuth 凭据。任务遇到访问限制、登录或验证页面时会停止。SQLite 只保存提取的内容和匿名作者标识。

每个社区采用 Reddit 网页的相关性排序。普通英文关键词直接搜索，例如 `model y`。Safari 读取页面已经加载的评论，折叠回复和页面缺失的字段会影响实际覆盖。使用该模式时仍适用 [Reddit 的自动化规则](https://support.reddithelp.com/hc/en-us/articles/360043512931-Don-t-break-the-site)。

## 连接 Reddit OAuth

Reddit 要求先批准应用的数据访问用途。如果属于商业用途，Reddit 要求书面许可。获得批准及凭据后，把 `.env.example` 复制为 `.env`，填入 `REDDIT_CLIENT_ID`、`REDDIT_CLIENT_SECRET`、`REDDIT_USER_AGENT` 并重启服务。详情见 [Reddit Responsible Builder Policy](https://support.reddithelp.com/hc/en-us/articles/42728983564564-Responsible-Builder-Policy)。

凭据由服务端读取。网页采集使用 HMAC 生成作者匿名标识。如果要在重启后保持标识稳定，请在 `.env` 中配置随机的 `AUTHOR_HASH_SALT`。数据库默认位于 `data/reddit_collector.db`，可用 `REDDIT_DATABASE_PATH` 指定。

## 统计口径

- Reddit 搜索按相关性排序。结果量、采集量、Reddit 报告的评论量、未展开回复和截断情况均在仪表板可见。
- 帖子及评论按 Reddit ID 去重。分析会剔除删除和空白内容，以及同一作者在同一帖中重复发布的相同评论。采集快照保留用于回溯的原文、时间、匿名标识、父评论关系和可用互动数据。
- 车型、品牌及常见配件用别名词典识别，查询词原样匹配另有视图。每篇帖子或评论对同一实体贡献一次提及。涉及帖子数按帖子 ID 去重。
- 语言识别覆盖已清洗的文本。英文使用 VADER，中文使用本地情感词典。平均情感和负面比例使用有情感评分的评论，负面阈值为分数低于 −0.05。
- 主题以 TF-IDF 和 KMeans 从样本评论中归纳。高严重度线索通过安全事件词组和局部否定筛查识别，点击案例可核对当次采集的原文和上下文。
- 覆盖率以已保存评论数除以有报告总量的帖子的 Reddit 评论数。搜索样本受排名、每帖上限、折叠回复和时间范围影响。

## 接口与导出

[交互式 API 文档](http://127.0.0.1:8000/docs)提供请求参数和响应结构。

| 操作 | 接口 |
| --- | --- |
| 以关键词创建采集任务 | `POST /jobs`，例如 `{"source":"reddit_safari","keywords":["Model Y","winter range"],"keyword_operator":"AND"}` |
| 运行离线示例 | `POST /jobs/demo` |
| 查看任务进度或分析 | `GET /jobs/{job_id}` 或 `GET /jobs/{job_id}/analysis` |
| 查看当次保存的帖子、评论和匿名作者 | `GET /jobs/{job_id}/threads/{thread_id}` |
| 导出完整任务 JSON 或实体指标 CSV | `GET /export/jobs/{job_id}.json` 或 `GET /export/jobs/{job_id}/products.csv` |

SQLite 保存任务历史和快照。当前服务面向本机使用，后台任务在服务重启后会标记为中断。真实数据的保留与移除须遵守获得批准的条款，当前版本尚无自动同步 Reddit 删除状态的功能。详情见 [Reddit Data API Wiki](https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki)。

## 验证

```bash
uv run --locked python -m unittest discover -s tests -v
node --check reddit_collector/static/app.js
```


## 源码目录

- `reddit_collector/` 包含采集器、分析、SQLite、命令行和 HTTP 服务。
- `reddit_collector/static/` 包含浏览器界面，无需前端构建。
- `tests/` 包含使用合成样本的测试。
- `.env.example` 提供可选的本地配置模板。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。
