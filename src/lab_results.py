"""Export the current Lab result and its already-rendered plots; no controller logic."""
import html
import json


def write_report(out,summary,config,title,context,images):
    def table(headers,rows):
        return '<table><tr>'+''.join('<th>'+html.escape(x)+'</th>' for x in headers)+'</tr>'+''.join(
            '<tr>'+''.join('<td>'+html.escape(f'{v:.5f}' if isinstance(v,float) else str(v))+'</td>' for v in row)+'</tr>' for row in rows)+'</table>'
    truth=summary.get('injected_truth',dict(gains=config['gains'],offsets_A=config['offsets']))
    actual=summary['final_gains']+summary['final_offsets_A']; injected=truth['gains']+truth['offsets_A']
    baseline=summary.get('comparison_summary'); frozen=(baseline['final_gains']+baseline['final_offsets_A']) if baseline else None
    rows=[]
    for i,name in enumerate(('Charge gain','Discharge gain','Charge offset (A)','Discharge offset (A)')):
        rows.append([name,injected[i],actual[i]]+([frozen[i]] if frozen else []))
    fit=table(['Parameter','Injected (simulation)','Controller calibration']+(['Frozen comparison'] if frozen else []),rows)
    metrics=table(['Metric','Value'],[[k,summary.get(k,'Not measured')] for k in ('target_energy_J','buffer_rmse_J','minimum_buffer_J','minimum_referee_buffer_J','buffer_never_zero','buffer_empty_s','referee_buffer_empty_s','first_buffer_zero_s','first_referee_buffer_zero_s','switching_on_s','voltage_blocked_s','switching_while_voltage_blocked_s','accepted_windows')])
    stages=summary.get('checkpoints',[])
    stage_table=table(['Stage','End (s)','Buffer RMS (J)','Map RMS (A)','Charge windows','Discharge windows'],[[s[k] for k in ('label','end_s','buffer_rmse_J','affine_map_rmse_A','charge_windows','discharge_windows')] for s in stages]) if stages else ''
    pictures=''.join('<h2>'+html.escape(name)+'</h2><img src="'+html.escape(path)+'" alt="'+html.escape(name)+' plots from this run">' for name,path in images.items())
    (out/'report.html').write_text('''<!doctype html><meta charset="utf-8"><title>SCV2 Lab run</title>
<style>body{font:16px system-ui;max-width:1200px;margin:36px auto;padding:0 20px;color:#222}img{width:100%}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{padding:10px;text-align:right;border-bottom:1px solid #ddd}td:first-child,th:first-child{text-align:left}a{color:#1f6f5f}pre{white-space:pre-wrap;font-size:13px}</style>
<h1>'''+html.escape(title)+'''</h1><p>'''+html.escape(context)+'''</p><p>This report uses the exact result displayed in Test Lab. Its images are exported from the Lab plots; no separate simulation is run. Injected values are evaluator-only simulation assumptions, not measurements from a physical board.</p>'''+metrics+fit+pictures+stage_table+'''
<p>Calibration map error is evaluated on the same +/-2 to 8 A grid used by the validation script. Buffer error is a separate metric. A good calibration does not guarantee the 30 J target is physically reachable. Learning state is simulated; real robot recordings remain passive. No confidence intervals are inferred from one seed.</p>
<p><a href="simulation.csv">Full trajectory</a> | <a href="simulation_summary.json">Metrics</a> | <a href="simulation_config.json">Effective settings</a> | <a href="controller_state.json">Resumable calibration</a></p>
<details><summary>Effective configuration</summary><pre>'''+html.escape(json.dumps(config,indent=2))+'''</pre></details>''',encoding='utf-8')
