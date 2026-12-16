> 以下保留原始源码的来源与许可说明。涉及核心插件、外部设计技能和目录结构的描述适用于拆分前的工程，扩展交付范围以清单和构建脚本为准。

# 来源与许可说明

“第三方”指本项目使用或按需下载的外部开源资料，不是网关、用户或其他业务模块。本文件用于说明来源和保留许可；原来分散的 third-party 目录已取消。

## 外部技能

GitHub 仓库、固定提交、目录与摘要统一记录在 skills.json。frontend-design、ui-ux-pro-max、emil-design-eng 的 bundled 标记为 true，完整副本位于 skills/，各附原始 LICENSE 和 provenance.json（包含上游文件摘要）；其他条目按需下载。安装或构建不会运行其脚本或启用 hooks。使用时按实际选中的技能路径访问资源，固定上游版本只约束插件副本，不覆盖用户已有版本。

| 技能 | 上游仓库 | 原引入许可 |
| --- | --- | --- |
| vue、pinia、vite、vitest、unocss | https://github.com/antfu/skills | MIT |
| frontend-design | https://github.com/anthropics/skills | Apache-2.0 |
| design-taste-frontend | https://github.com/leonxlnx/taste-skill | MIT |
| emil-design-eng | https://github.com/emilkowalski/skills | MIT |
| systematic-debugging、verification-before-completion | https://github.com/obra/superpowers | MIT |
| ui-ux-pro-max | https://github.com/nextlevelbuilder/ui-ux-pro-max-skill | MIT |

内置三项本次按清单固定提交引入，保留上游正文、数据和脚本；同源符号链接仅实体化为包内文件，跨宿主元数据转换由 provenance.json 记录。其他条目仍按需获取。实际版本以清单和技能目录中的许可为准，第三方许可不自动适用于本项目自有内容。

## 校验资料与可选 UI 包

references/plugin.schema.json 是 Agent Plugins 1.0.0 官方清单 Schema 的离线副本，来源：https://agent-plugins.org/schemas/1.0.0/plugin.schema.json 。只用于结构校验，不是额外服务。

references/hmi-common-components 保存四项 Vue 3 SFC 封装示例，每项有独立 README，保留必要辅助源码、键盘补丁和来源记录；不包含测试、Demo 工程或词库数据。原 hmi-ui.zip 已移除，避免重复维护。它不进入默认助手包，显式包含组件时才随包提供；采用时保留原说明和许可。组件自身未明确发布许可时不擅自标记为 MIT，React 项目也不能直接导入 .vue 组件。

## 自有指导与用户资料

本项目自有技能和规则由维护者维护；整体发布许可仍由维护者决定。PLC／运动审查根据用户提供的资料适配，来源摘要与范围在 skills/plc-motion-review/provenance.json 中记录；不包含原附件或个人路径，不推定额外发布许可。

## Superpowers 方法适配与许可

上游：https://github.com/obra/superpowers ，参考版本 7.0.2，固定提交 `22f0b463e7a5e579904dd6211a520321035526f7`。本项目参考其 using-superpowers、brainstorming、writing-plans、executing-plans、subagent-driven-development、requesting-code-review 和 receiving-code-review 的入口、渐进披露、任务交接和审查方法，并在 references/engineering-method.md 及既有技能中进行工业场景适配。具体映射和本项目约定见该参考文件。

直接按需安装的技能仅为 systematic-debugging 和 verification-before-completion；完整子目录、支持资料、LICENSE、源文件摘要均保留。未复制上游启动 hooks、可视化服务或遥测，也不把其所有技能加入默认安装。

## 上游许可

本页适配的 Superpowers 方法部分保留以下许可；原版按需技能安装时另保留各自 LICENSE。

```text
MIT License

Copyright (c) 2025 Jesse Vincent

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
