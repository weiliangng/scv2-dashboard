"""D1 read-only learner evidence. The MCU owns fitting and eligibility policy."""
import re

FIELDS = ('controller_ms', 'build_tag', 'uid', 'reset_flags', 'accepted', 'rejected',
          'windows_p', 'windows_n', 'mean_p_uA', 'spread_p_uA', 'mean_n_uA', 'spread_n_uA',
          'gain_threshold_uA', 'gain_eligible', 'last_rejection', 'sigma_mJ',
          'residual_mJ', 'weight_ppm', 'window_ms', 'min_on_us', 'max_sigma_uA')
HEX = {'build_tag': 8, 'uid': 24, 'reset_flags': 8}
SIGNED = {'mean_p_uA', 'spread_p_uA', 'mean_n_uA', 'spread_n_uA', 'gain_threshold_uA',
          'sigma_mJ', 'residual_mJ', 'weight_ppm', 'min_on_us', 'max_sigma_uA'}
INVALID = -2147483648


def parse_d1(line):
    parts = line.strip().split(',')
    if parts[0] == 'D2':
        if len(parts)!=5:raise ValueError('D2 identity field count mismatch')
        keys=FIELDS[:4]
        result={}
        for key,value in zip(keys,parts[1:],strict=True):
            if key in HEX:
                if not re.fullmatch(r'[0-9A-Fa-f]{%d}' % HEX[key],value):raise ValueError(f'D2 invalid {key}')
                result[key]=value.upper()
            else:
                if not re.fullmatch('[0-9]+',value) or int(value)>0xffffffff:raise ValueError('D2 invalid timestamp')
                result[key]=int(value)
        result['diagnostic_revision']=2
        return result
    if parts[0] != 'D1':
        return None
    if len(parts) != len(FIELDS) + 1:
        raise ValueError(f'D1 has {len(parts)-1} fields; expected {len(FIELDS)}')
    result = {}
    for key, value in zip(FIELDS, parts[1:], strict=True):
        if key in HEX:
            if not re.fullmatch(r'[0-9A-Fa-f]{%d}' % HEX[key], value):
                raise ValueError(f'D1 invalid {key}')
            result[key] = value.upper()
        else:
            if not re.fullmatch(r'-?[0-9]+' if key in SIGNED else r'[0-9]+', value):
                raise ValueError(f'D1 invalid {key}')
            number = int(value)
            low, high = (-2147483648, 2147483647) if key in SIGNED else (0, 0xFFFFFFFF)
            if not low <= number <= high:
                raise ValueError(f'D1 out-of-range {key}')
            result[key] = number
    if result['gain_eligible'] > 3:
        raise ValueError('D1 invalid gain eligibility mask')
    return result


def evidence_text(d):
    if d.get("diagnostic_revision")==2:return "Referee gain/offset learner removed. D2 reports board identity; local identification evidence is in L1."
    notes = []
    for bit, name, suffix in ((1, 'Charge', 'p'), (2, 'Discharge', 'n')):
        spread = d[f'spread_{suffix}_uA']
        threshold = d['gain_threshold_uA']
        measured = 'invalid' if spread == INVALID else f'{spread/1e6:.3f} A'
        target = 'invalid' if threshold == INVALID else f'{threshold/1e6:.3f} A'
        gate = 'gain eligible' if d['gain_eligible'] & bit else 'gain needs evidence/current variation'
        notes.append(f'{name}: spread {measured} / {target}; {gate}')
    reasons = ('accepted', 'unknown input', 'energy rail', 'insufficient on-time',
               'excess uncertainty', 'fit failed')
    reason = d['last_rejection']
    attempt = reasons[reason] if reason < len(reasons) else f'reason {reason}'
    if not d['accepted'] and not d['rejected']:
        attempt = 'no completed observation'
    elif reason == 0 and d['weight_ppm'] == 0:
        attempt = 'no accepted attempt reported since learner initialization'
    return ('; '.join(notes) + f'. Last window: {attempt}. '
            'Eligibility and flat parameters alone do not prove calibration has settled.')
