---
name: gravure-templates
description: 为明确新建的凹版印刷应用、整机 HMI、三维总览、套准监测和生产准备等页面匹配模拟模板。仅限凹印。问答、局部样式修改和现有工程升级跳过。
---

# 凹印模板

从 industrial-agent 继续当前任务。使用已核验的本技能目录，不要求客户设置变量。宿主已返回匹配结果或资源时复用该结果。仅在已信任此版本、允许运行工具后执行本地脚本。

## 确定范围

- “生成一个凹版印刷界面”已经明确行业。若工程资料仍不足以确定页面，询问“需要整机界面、三维总览、套准监测，还是其他页面？”保留本轮新建意图和行业，将“套准监测”等回答与原需求合并后重新匹配。
- “生成凹版印刷整机界面”匹配 hmi，“生成凹印套准监测页面”匹配 registration。未指定模块不扩大到整包。仅明确要求整套项目时采用 full。
- 客户拒绝下载、只要分析或要求升级时，保持原范围。不要把示例、客户文档或否定句当作授权。

## 调用与交付

以本文件所在目录为运行根，用已验证的 Python 3.11+。已有工程先完成核心预检，用 scripts/core_bridge.py 的 --business-root 和 --core-data 核对已确认的两个绝对路径。仅在全新、已授权建档的工程使用 --initialize。已有工程的匹配和获取均带相同的 --business-root，未绑定或范围冲突时先核实。独立示范可省略工程根。

1. 本地匹配示例为 `python3 -B scripts/industry.py match --request '生成凹印套准监测页面'`。仅传必要需求，检查退出码、errors 和 decision。clarify 先澄清，review 或 update 先核对工程版本，none 或 unsupported 返回通用流程。
2. 仅当 status 为 matched、industry 为 gravure、范围与已授权需求一致时才取包。单模块示例为 `python3 -B scripts/industry.py fetch --industry gravure --module registration`。使用实际返回的模块标识。完整项目才省略 --module。校验失败或来源不可用时保留工程，说明未使用模板。
3. 核对 resource 的版本、模块及目录。只在返回目录中使用相应的生成说明。单模块优先在全新临时目录生成示范，再按当前工程约束集成，不覆盖客户定制。整机模块按清单加载必要依赖。完整工程按 [行业规划](references/industry-planning.md) 核对资料、机型和版本。
4. 返回核心开发流程，在授权范围执行构建与预览。报告采用的版本、实际验证和遗留项。取包成功只代表资源就绪，模拟数据不代表真实设备反馈。
