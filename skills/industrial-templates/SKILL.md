---
name: industrial-templates
description: 按需生成凹印整机 HMI、套准监测与历史曲线、工艺与生产准备、工业三维整线、转运吊运仿真、园区楼栋和污水处理液位回放。仅用于明确新建应用、示范或模块的任务。问答、局部样式调整和升级不取新模板。
---

# 工业模板

沿用 industrial-agent 主入口。以已核验的本技能目录为运行根，使用兼容的 Python 3.11+。如上游已返回资源，直接核对并复用。客户无需填写环境变量。下载、执行和写入遵循宿主授权，模板只用于模拟。

## 选择模板

1. 仅将去除敏感内容的新建需求交给本地匹配。已有工程须先按核心流程预检，用 scripts/core_bridge.py 的 --business-root 与 --core-data 核对两个已确认的绝对路径。只有在获准建档且扩展资料区全新时才用 --initialize。已有工程在所有命令中传同一个 --business-root。独立示范可省略。
2. 执行 `python3 -B scripts/industry.py match --request '生成一个凹印套准历史曲线页面'`，按实际请求替换参数，检查退出码、errors 和 decision。clarify 时仅问业务范围。例如“生成一个凹版印刷界面”可追问页面种类，回答“历史曲线”时保留原来的凹印行业和新建意图。没有行业依据时不猜测。review、update 先核对旧版本与客户定制，none、unsupported 沿用通用流程。
3. 只有 matched 且允许获取时才执行 `python3 -B scripts/industry.py fetch --industry gravure --module history`。使用实际匹配的标识，仅 scope 为 full 时省略 --module。单项缺失不扩大为整包。检查 resource 中的行业、模块、目录与版本，缓存可复用。未通过校验时保留工程，说明失败原因。
4. 在返回目录按下表选择入口。项目一律生成在全新的目录内，再按已授权范围移植。生成脚本和 npm 仅针对已核验来源。按锁文件安装依赖，构建并从实际页面验证交互，报告版本和未验证项。

| 需求 | 标识与操作 |
| --- | --- |
| 套准历史或套准监测 | history 使用 skills/registration-history-ui，registration 使用 skills/registration-monitor-ui。在对应目录运行 `node scripts/create-project.mjs 新目录`。前者默认进入 PU3 历史曲线，后者默认进入当前偏差。 |
| 工艺调试、生产准备、机型配置、金属部件 | engineering、preparation、configuration、metallic 分别读取资源目录下对应的 SKILL.md。 |
| 凹印整机 HMI | hmi 自动获取 preparation 和 overview 依赖。运行 `node skills/hmi-development/scripts/create-gravure-hmi.mjs 新目录`，核对机型。仅明确整套项目才取完整凹印包，见 [行业规划](references/industry-planning.md)。 |
| 工业三维 | 见下节。 |
| 污水处理 | wastewater 提供沉淀池液位模拟。按 [行业规划](references/industry-planning.md) 建档及预检后，在技能根用 scripts/industry.py sync、generate、check。传同一业务根和已核实参数，在新目录生成离线回放并检查场景切换和水池数。 |

## 三维生成与验收

从资源目录执行 `node skills/hmi-screen-design/examples/industrial-3d/scripts/create-project.mjs 预设名 新目录`。只读取目标预设的说明。样例是起点，缺少尺寸和现场数据时标注假设。

- gravure 的 overview 模块使用预设 gravure，按 [凹印整线](references/gravure.md) 核对辊隙、色组、走料和拾取。
- transfer 使用预设 transfer，按 [吊运与物流设备](references/other-equipment.md) 跟踪同一物件的归属，验证暂停和继续。输送线需按要求调整机构和轨迹。
- campus 使用预设 campus，按 [空间浏览](references/spatial.md) 点选两栋建筑并旋转、缩放、复位，核对详情同步。
