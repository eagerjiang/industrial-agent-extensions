"""Offline, read-only level playback for isolated simulation artifacts."""
import json

# A minimal data viewer keeps no-pack and legacy JSON simulations usable offline.
PREVIEW = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>本地模拟</title>
<style>body{font:18px system-ui;margin:5%;color:#173a4a}button,select{font:inherit;padding:12px;margin:6px}
p{border-left:5px solid var(--brand,#197d8e);padding:10px}</style>
<h1>本地模拟 · 未连接设备</h1><div></div><select aria-label="模拟场景"></select>
<button>播放模拟</button><button>下一帧</button><button>重置</button><section></section>
<script src="simulation.js"></script><script>
document.querySelector('div').textContent=simulation.summary;
document.body.style.setProperty('--brand',simulation.model.primaryColor||'#197d8e');
const select=document.querySelector('select'), [play,step,reset]=document.querySelectorAll('button');
for(const name of Object.keys(simulation.scenarios)) select.add(new Option(name,name));
const cards=simulation.objects.map(name=>{
  const row=document.createElement('p'), value=document.createElement('strong');
  row.append(name+' · ',value); document.querySelector('section').append(row); return value;
});
let frame=0,timer=null;
function render(){
  const series=simulation.scenarios[select.value];
  cards.forEach((card,i)=>card.textContent=series[(frame+i)%series.length]+'%');
}
function pause(){clearInterval(timer);timer=null;play.textContent='播放模拟'}
function next(){frame++;render()}
play.onclick=()=>{if(timer!==null)return pause();timer=setInterval(next,1000);play.textContent='暂停模拟'};
step.onclick=()=>{pause();next()};
reset.onclick=select.onchange=()=>{pause();frame=0;render()};
render();
</script></html>"""

FIELDS = {
    'tankCount': {'min': 1, 'max': 12, 'default': 1, 'affects': ['overview', 'simulation']},
    'primaryColor': {'affects': ['overview']},
}


def files(plan, assets):
    model = plan['model']
    count = model['tankCount']
    origin = {'source': '客户资料', 'confirmed': '已确认要求', 'simulation': '模拟假设'}
    basis = origin[plan['basis']['tankCount']['origin']]
    summary = f"沉淀池数量依据为{basis}，共 {count} 座。液位为假设的模拟值，未连接现场设备。"
    data = {
        'industry': plan['industry'], 'version': plan['version'], 'model': model,
        'summary': summary, 'objects': [f'沉淀池 {i + 1:02d}' for i in range(count)],
        'scenarios': plan.get('scenarios', {'演示': [40, 45, 50, 45]}),
    }
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).replace('<', r'\u003c')
    page = assets / 'references/industries/level.html.in'
    return {
        'index.html': page.read_text(encoding='utf-8') if plan.get('version') not in (None, '1.0.0') else PREVIEW,
        'simulation.js': 'const simulation = ' + payload + ';\n',
        'README.md': f"# 污水处理模拟\n\n离线打开 index.html，选择场景并播放或逐帧查看。\n\n"
                     f"{summary}\n\n资源版本 {plan['version'] or '无外置包'}。真实接口、单位和控制条件待核实。\n",
    }


def generate(target, plan, assets):
    content = files(plan, assets)
    target.mkdir(parents=True, exist_ok=False)
    for name, text in content.items():
        with (target / name).open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(text)


def check(target, plan, assets):
    expected = files(plan, assets)
    errors = []
    actual = {}
    if target.is_symlink() or not target.is_dir():
        return actual, ['隔离模拟目录缺失或路径异常']
    if {p.name for p in target.iterdir()} != set(expected):
        errors.append('模拟目录文件缺失或包含额外资源')
    for name, text in expected.items():
        path = target / name
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != len(text.encode())
                or path.read_bytes() != text.encode()):
            errors.append(name + ' 与模拟目标不一致')
        elif name == 'simulation.js':
            actual = json.loads(path.read_text(encoding='utf-8').removeprefix('const simulation = ')[:-2])['model']
    return actual, errors
