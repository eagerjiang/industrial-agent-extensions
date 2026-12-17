# 用客户 Demo 核对凹印业务

[业务模型 v1](gravure-model.json)是可选功能目录。先按本次需求确定功能，再查对应的 fields、uses 和 rule。字段名用于讨论需求与追溯证据，不生成设备地址。整线示范、页面模板、客户原始接口各自维护。单项需求只处理相关字段，不能因为目录里有某个功能就给客户增加控制逻辑。

## 何时对照源码

主入口能从本次相关源码和原件核实所需接口时，直接沿用原工程。仅查业务定义、字段依赖和独立读回要求时查模型即可。比如核对配方保存与应用的区别，分别查看 recipe.save 和 recipe.apply 的 feedback 与 completion。无需扫描 Demo。

仅需复查工程职责、ServiceCom 证据或快照变化时可用 `engineering_check.py`。需要将凹印业务对象、测量假设或命令完成条件与工程逐项比对时，直接用下方 `gravure_model.py`。每次调用包含一次工程扫描，不需要先运行前者。两个工具都递归读取单个业务根内符合条件的源码、配置和资料。仅在该范围已获读取授权时运行。不能将部分文件的授权扩大到整个目录。

## 只读入口

在已核实的扩展运行根使用兼容的 Python 3.11+。下面以八色目标为例。始终传实际业务根，无主档案时省略 --core-data，已有核实的主档案时传同一绝对路径。可加 --baseline 指向该工程既有的五份检查记录。标准输出为本地 JSON，不落盘、不取包、不执行工程代码。扩展索引另由 core_bridge 核验，工具成功不能解除索引异常。

```sh
python3 -B scripts/gravure_model.py --business-root "$DEMO" --units 8 --feature history
python3 -B scripts/gravure_model.py --business-root "$DEMO" --core-data "$CORE" --units 8 --unwind 1 --rewind 2 --recipe-units PU2,PU5,PU8 --reference-unit PU5 --field registration.trim
python3 -B scripts/gravure_model.py --business-root "$DEMO" --field tension.set --section "$SECTION"
```

仅传本次明确的目标或主入口已复核的有效资料。与行业规划的 model、basis、manualFields 和原件逐项核对，排除 simulationDefaults。来源冲突先处理受影响项。无依据就省略相应选项。工具不修改行业计划，也不判定工艺是否成立。

--feature 和 --field 可重复，取并集。selected 列出所选字段，variables 还包含所选功能的 uses 以及所选请求的直接前提、读回和效果字段。只查历史不会引入修正请求。省略两个选项时列出完整目录。筛选仅控制业务核对范围，扫描仍覆盖同一授权业务根。--section 每次传一个已核实的张力区段 ID，不按色组或卷轴数推断分区。

- target 表示需求。PU1 至 PUn、unwind1 等是逻辑标识，按实际走料、端和轴号对应客户稳定 ID。1 至 512 是单类对象的静态展开上限。仿真模板另有限制。
- 只给八色时只展开八个安装组。第二条示例中首单参与 PU2、PU5、PU8，基准 PU5，跟随组为 PU2、PU8。列表顺序不决定基准或跟前色关系。首单目标不能代替当前生效配方。followers 为 null 表示待核实，空数组表示已确认没有跟随组。
- roles 列出工程候选及相对文件和行号。features 按功能给出候选路径、跨功能依赖、待核实字段和请求对应的独立读回。needsEvidence 按维度列字段，关联 instances 的已知逻辑对象。轴和端只列已知的一侧或两侧，缺项见 unknown。completionChecks 列出逐项复核方法，具体工艺条件仍需原件。候选为空或有多个时先核对，禁止自行补建服务或选第一个工程。现有入口、路由、组件方式、通信客户端、服务、数据库和客户定制都要保留。
- dataFlows 保留原始通道和对象证据。分别核实控制侧定义、赋值时机、导出、各消费者、换算与质量。不把并行读取解释成串联转发。diagnosticOnly 排除已知基础诊断对象，unclassified 列出尚未解释的其他对象。未查到证据仅表示待核实。
- 两个入口都返回 advisoryOnly 和 sourceErrors。sourceErrors 表示静态证据有冲突、缺失、工具无法覆盖或基线已失效，阻止采用变量候选。回到接口实现、点表和原件核实，只暂停依赖未决证据的步骤。无报错仍须看警告与未验证项。
- validation 还包含仿真适配限制，详见 simulationAdapter.gaps。目录改名可能只需为仿真重新映射。未识别网关时可单独核对 HMI 直读证据，不能推定网关不存在或已验证。A 也不能授权 apply。独立 /api/gravure、模拟回读、写成功都不能证明实机动作。
- 退出码沿用工程检查。0 表示静态检查无阻塞，1 时区分 sourceErrors 与仿真适配差异，2 表示输入或访问错误。不得把适配器不兼容当作停止原工程开发的依据。所有模型结果保持 autoApply、productionReady、runtimeVerified 为 false。客户结果、路径和映射只在本地使用，禁止随包分发。

## 逐对象处理缺项

先查 variables 中的字段。candidates 按实例给出点名，完整元数据和源码位置沿点名查 dataFlows.objects。missing 列出尚无候选的已知对象，unknownEnds 另列未核实的收放卷端。按 missingEvidence 中对应的 kind 处理缺项。即使退出码为 0，也须检查以下状态。

| 状态 | 处理 |
| --- | --- |
| unknown-scope | 实例范围未知，missing 为 null。核实机型、参与组、基准、区段或实际会话 |
| not-applicable | 已确认对象列表为空。例如只有基准组，不显示该组自身偏差 |
| manual-review | 复合字段、服务记录、权限及派生量等按真实接口核实，不强行拆成单个点 |
| unmapped、partial | 无候选或只覆盖部分实例。保留已有证据，不复制相邻组或另一轴的值 |
| candidate-only | 静态候选，仍须核实来源、方向、工况、质量及持续性 |

对每个 commandChecks 请求分别查看 prerequisites、required、completion 与 effectChecks。instances 按同一对象列 request、readbacks、missing 和 unitsToReconcile。缺少请求或任一必需读回、同一物理量的单位不一致时保留 incomplete，不能自动换算。张力 A 区的实测不能补 B 区，生效目标也不能代替实测。套准修正结果与修正后对应方向的偏差分别验收。界面只读展示仍须区分真零、缺样和失效。

静态结果始终保持 independentFeedbackVerified 和 operationEnabled 为 false。逐项按 contracts.independentFeedback 查实际记录。写应答、受理、执行、独立采样分别核实，同一请求的对象、时序、版本和有效工况必须可追溯。超时或重连先对账，不自动重发。缺口只影响依赖它的操作。

## 有原件依据时复核变量候选

可选。宿主核实真实点表和源码后，向同一命令追加 --review-stdin，从标准输入传入单个 JSON 对象。不得要求客户手写内部结构。以下结构只示意字段，尖括号内容须按当前工程替换，数值取自独立依据，不能抄回待比对的导出充当证据。

```json
{
  "context": "<同根同目标本次报告的 context>",
  "bindings": [{
    "field": "motion.speed",
    "instance": "line",
    "key": "<真实点名>",
    "basis": {"path":"<已扫描的业务依据相对路径>", "line":1},
    "expected": {
      "oid":"<整数>", "sid":"<整数>", "type":"<数值类型>", "is_read_only":"<布尔值>",
      "unit":"<原始单位>", "multiplier":"<数值>", "offset":"<数值>"
    }
  }]
}
```

context 绑定工程、源文件摘要、主档案检查、模型、目标和选定字段。模型更新或范围变化后重新取值。原 measurements 入口仍只收测量，与 bindings 二选一。bindingReview 保留全部候选，measurementReview 仅列测量。只提交有证据的行，其余留作缺项。无效行会拒绝本次输入，不静默丢弃冲突。

- 只核对本次 ServiceCom 证据可追踪的标量。instance 使用 instances 中对应的 ID。basis 需指向本次扫描内独立依据的行号，行内有完整点名，非整线字段另有对应实例标识。真实 ID 与逻辑 ID 不一致、依据分散或仅有别名时按原件人工核对，不能修改客户原件来满足格式。
- 数值字段核对地址、类型、读写属性、单位、倍率与偏移。布尔状态与动作只接受 BOOL，枚举和对象标识只核对整数编码，须另查含义。这几类非数值字段的 expected 仅传 oid、sid、type 和 is_read_only。
- 请求需可写，另加 `"handler":{"path":"<RT 处理源码相对路径>","line":1}`。工具核对同一对象中的 key 与 writeable 声明、HMI 写接口，以及指定 RT 行对该请求点的引用。不会发送请求。复合请求或其他写法另查原接口。
- 读回需只读，核对 RT 赋值与 HMI 引用。拒绝诊断点、重复使用同一源点或实例字段、仅常量赋值、可识别的请求回显及已映射的目标值复制。静态规则只识别部分源码写法，不能排除间接回显、初始化函数或仿真分支。

工具核对依据位置存在、元数据一致、RT 赋值与 HMI 静态引用。它无法确认原文含义、采样是否持续、物理量是否适用、写入权限是否生效或反馈是否独立。因此 candidate-only 仍留在 needsEvidence。请复核引用是否来自示例、初始化常量或仿真分支。按实际接口逐条核对请求、应答、受理、执行、独立状态与工况，超时先对账。真实控制、仿真和现场验证分别记录。
