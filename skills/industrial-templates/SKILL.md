---
name: industrial-templates
description: 按需生成凹印整机 HMI、套准监测与历史曲线、工艺与生产准备、工业三维整线、转运吊运仿真、园区楼栋和污水处理液位回放。仅用于明确新建应用、示范或模块的任务。问答、局部样式调整和升级不取新模板。
---

# 工业模板

沿用 industrial-agent 主入口。以已核验的本技能目录为运行根，使用兼容的 Python 3.11+。如上游已返回资源，直接核对并复用。客户无需填写环境变量。下载、执行和写入遵循宿主授权，模板只用于模拟。

## 选择模板

已有工程先由主入口核实目标、相关源码、接口和数据流。只读取用户指定或已登记且授权的资料。仅向本地匹配传脱敏的业务需求。以下规则只决定 match 和 fetch 的参数，省略业务根不改变开发目标。

保留原话中的限制。问答、只要方案、禁止取包、拒绝模板或扩展时不获取资源。明确不联网时不自动取包。禁止连接设备只约束设备操作，不能据此推断允许下载。后续澄清和按标识调用仍须遵守同一限制。

“在已有 Demo 中”说明在哪个工程开发。“写个凹版印刷机”只明确了行业，先确认要整机界面、三维总览、具体模块还是完整项目。“在已有 Demo 中添加凹印整机 HMI”只选 hmi 和必要依赖。保留原工程或提及项目名称不代表需要整包。

- 独立示范、已确认没有扩展索引的 Demo，两个命令均省略 `--business-root`，按需求选包。普通开发不创建资料目录、档案或索引。仅有主档案或宿主环境设置不代表已建扩展索引。
- 已有 `.industrial-agent/project.json` 时，用 `python3 -B scripts/core_bridge.py --business-root "$DEMO" --core-data "$CORE"` 只读核对同一工程的两个绝对路径。仅在 ready 且范围和版本核实后，两个命令都追加同一个 `--business-root "$DEMO"`，以工程内结果为准。
- 未确定是否有扩展索引时可运行 `python3 -B scripts/core_bridge.py --business-root "$DEMO"`。仅成功返回 unbound 和 request-only 表示可按需求匹配。索引残缺、归属冲突、核对失败或资料权限不明时停止相关操作，不得删除参数重试。仅在用户明确要求建档、主档案已核验且扩展资料区全新时才可用 --initialize。

1. 复用主入口在同一范围已核验的结果，缺少匹配或资源时再执行对应步骤。
2. 执行 `python3 -B scripts/industry.py match --request '生成一个凹印套准历史曲线页面'`，按实际请求替换参数，检查退出码、errors 和 decision。clarify 时仅问业务范围。例如“生成一个凹版印刷界面”可追问页面种类，回答“历史曲线”时保留原来的凹印行业和新建意图。没有行业依据时不猜测。review、update 先核对旧版本与客户定制，none、unsupported 沿用通用流程。
3. 只有 matched 且允许获取时才执行 `python3 -B scripts/industry.py fetch --industry gravure --module history`。使用实际匹配的标识，仅 scope 为 full 时省略 --module。单项缺失不扩大为整包。检查 resource 中的行业、模块、目录与版本，缓存可复用。未通过校验时保留工程，说明失败原因。
4. 在返回目录按下表选择入口。独立示范在新目录生成，已有工程按下节核对源码并在授权范围内移植，不默认另建项目。生成脚本和 npm 仅针对已核验来源。按锁文件安装依赖，构建并从实际页面验证交互，报告版本和未验证项。

| 需求 | 标识与操作 |
| --- | --- |
| 套准历史或套准监测 | history 使用 skills/registration-history-ui，registration 使用 skills/registration-monitor-ui。在对应目录运行 `node scripts/create-project.mjs 新目录`。前者默认进入 PU3 历史曲线，后者默认进入当前偏差。 |
| 工艺调试、生产准备、机型配置、金属部件 | engineering、preparation、configuration、metallic 分别读取资源目录下对应的 SKILL.md。 |
| 凹印整机 HMI | hmi 自动获取 preparation 和 overview 依赖。运行 `node skills/hmi-development/scripts/create-gravure-hmi.mjs 新目录`，核对机型。仅明确整套项目才取完整凹印包，见 [行业规划](references/industry-planning.md)。 |
| 工业三维 | 见下节。 |
| 污水处理 | wastewater 提供沉淀池液位模拟。普通取包沿用上述流程。需要基于已建索引生成离线回放时才按[行业规划](references/industry-planning.md)在技能根用 scripts/industry.py sync、generate、check，核对场景切换和水池数。 |

## 已有工程先核对源码

按任务复用主入口已核实且未变化的证据，能定位实际目标、接入位置和相关数据流就直接开发。匹配、取包、独立示范均不需要扫描工程。首次开发、完整应用或命中凹印也不自动运行分析脚本。

- 单页沿用原路由、组件和服务。例如新增套准历史页，核对历史查询、色组与方向、单位、时间窗和缺样处理。仅查字段或完成判据时直接查[凹印模型](references/gravure-model.json)的相关功能。
- 涉及数据绑定时，从实际控制器或服务定义、赋值与发布追到消费者，核实权限、换算和质量。涉及命令还要分别核实联锁、受理、执行、独立状态读回与完成条件。写应答、模拟值和模板默认值不能证明设备动作。
- 目标、接口或依据冲突时先查源码与授权原件，只追问仍阻塞的事项。保留原通信、服务及客户定制。完整项目另核对整包集成说明，依赖索引的操作仍须先核验索引。

### 按需辅助检查

仅在有具体疑点或明确要求复查，且已获准扫描同一业务根内的源码和资料时，从本技能根选择一项。仅读取部分文件的授权不适合整根扫描。

| 待核实问题 | 只读工具 |
| --- | --- |
| 项目职责、ServiceCom 静态链路、主档案漏登或本地快照差异 | `python3 -B scripts/engineering_check.py --business-root "$DEMO"` |
| 需要把凹印功能、对象、变量候选或命令反馈要求与源码逐项对照 | 按[凹印业务核对](references/gravure-model.md)执行 `python3 -B scripts/gravure_model.py --business-root "$DEMO" --feature history`。按任务替换功能或用 --field 指定字段。已包含工程检查，不预跑上一项。 |

两者始终传真实业务根。已有核实的主档案时追加 `--core-data "$CORE"`，无档案不补建。两者均不代替索引校验。

凹印核对先看 variables 的适用对象、候选和缺项，再按 commandChecks 逐对象核实前提、请求、独立读回及效果。按 missingEvidence 处理缺项。缺样不补零，未确认的操作不启用，超时先对账。candidate-only 不能证明反馈独立或动作完成。

退出码 0 仍需复核警告，1 时区分 sourceErrors 与仿真适配器的 gaps，2 时检查输入和访问权限。证据不足或协议不支持时回到实际源码核实，暂停依赖未决问题的部分。A/B/C 和 nextStep 仅评价原仿真适配器，不授权 apply，也不决定原工程能否开发。取包、静态检查、构建、仿真和设备验证分别报告。

## 三维生成与验收

从资源目录执行 `node skills/hmi-screen-design/examples/industrial-3d/scripts/create-project.mjs 预设名 新目录`。只读取目标预设的说明。样例是起点，缺少尺寸和现场数据时标注假设。

- gravure 的 overview 模块使用预设 gravure，按 [凹印整线](references/gravure.md) 核对辊隙、色组、走料和拾取。
- transfer 使用预设 transfer，按 [吊运与物流设备](references/other-equipment.md) 跟踪同一物件的归属，验证暂停和继续。输送线需按要求调整机构和轨迹。
- campus 使用预设 campus，按 [空间浏览](references/spatial.md) 点选两栋建筑并旋转、缩放、复位，核对详情同步。
