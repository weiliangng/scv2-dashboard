"""Direct presentation of reported board decisions; no desktop arbitration."""
from dataclasses import dataclass

FEEDBACK_NAMES = ('Link/source unavailable', 'Fresh feedback', 'Startup default',
                  'Command stale: holding budget', 'Energy intentionally disabled',
                  'Command explicitly disabled')
DECISION_NAMES = ('PROTECTION', 'IDLE / UVLO', 'NO SOURCE', 'MANUAL',
                  'CAN', 'UART', 'MEASURE', 'DIRECT GPIO')
CAN_PHASE_LABELS = {0: 'SOURCE UNAVAILABLE', 1: 'P/E FRESH', 2: 'AWAITING COMMAND',
                    3: 'HOLDING BUDGET', 4: 'ENERGY OFF', 5: 'COMMAND OFF'}


def feedback_text(phase):
    return FEEDBACK_NAMES[phase] if isinstance(phase, int) and 0 <= phase < len(FEEDBACK_NAMES) else 'Feedback not reported' if phase is None else 'Unknown feedback state'


def source_name(sample, fresh=True):
    if not sample or not fresh:
        return 'UNKNOWN'
    decision = sample.get('decision')
    return DECISION_NAMES[decision] if isinstance(decision, int) and 0 <= decision < len(DECISION_NAMES) else 'UNKNOWN'


def reported_budget(sample):
    """Untrimmed reported input budget, never the applied converter setpoint."""
    source = {4: 'can', 5: 'uart'}.get(sample.get('decision'))
    if source is None:
        return None
    if 'held_budget_mW' in sample:
        return sample['held_budget_mW'] / 1000.0
    # T1 reports no held budget or policy phase. Only show its selected fresh value.
    if sample.get(source+'_p_valid') and sample.get(source+'_p_fresh'):
        return float(sample[source+'_p'])
    return None


def reported_energy(sample):
    source = {4: 'can', 5: 'uart'}.get(sample.get('decision'))
    if source is None or ('feedback' in sample and sample['feedback'] != 1):
        return None
    if source == 'can' and sample.get('can_e_disabled'):
        return None
    if sample.get(source+'_e_valid') and sample.get(source+'_e_fresh'):
        return float(sample[source+'_e'])
    return None


def _flags(sample, source):
    def bit(key):
        return str(sample[key]) if key in sample else 'not reported'
    fields = ('p_valid', 'p_fresh', 'e_valid', 'e_fresh')
    if source == 'can':
        fields += ('e_disabled', 'swen', 'swen_valid', 'swen_fresh')
    else:
        fields += ('swen_req',)
    return '; '.join(source+'_'+key+'='+bit(source+'_'+key) for key in fields)


@dataclass(frozen=True)
class CanStatus:
    link: bool | None
    short: str
    detail: str
    warning: bool = False
    selected: bool = False


def can_status(sample, fresh=True):
    if not sample or not fresh:
        return CanStatus(None, 'UNKNOWN', 'Board telemetry unavailable / stale')
    selected = sample.get('decision') == 4
    link = bool(sample['can_link']) if 'can_link' in sample else None
    evidence = ('Link healthy (board RX/ACK evidence)' if link else 'No healthy CAN link reported by board') if link is not None else ('RX activity' if sample.get('can_bus') else 'No recent RX')+' (legacy firmware; ACK health unavailable)'
    if selected:
        phase = sample.get('feedback')
        short = CAN_PHASE_LABELS.get(phase, 'SELECTED' if phase is None else 'STATE UNKNOWN')
        warning = link is False or (phase is not None and phase not in (1, 4, 5))
    else:
        short = ('STANDBY' if link else 'NO LINK') if link is not None else ('RX ACTIVE' if sample.get('can_bus') else 'NO RX')
        warning = False
    age = sample.get('cmd_age_ms')
    age_text = 'never received' if age == 0xffffffff else f'{age} ms old' if age is not None else 'age not reported'
    detail = f"{evidence}; {'selected' if selected else 'not selected'} by board decision. "
    if selected:
        detail += feedback_text(sample.get('feedback'))+'. '
    return CanStatus(link, short, detail+f'CAN command {age_text}. '+_flags(sample, 'can'), warning, selected)


def uart_status(sample, fresh=True):
    if not sample or not fresh:
        return CanStatus(None, 'UNKNOWN', 'Board telemetry unavailable / stale')
    selected = sample.get('decision') == 5
    detail = ('Selected by board decision; '+feedback_text(sample.get('feedback')) if selected else 'Not selected by board decision')
    return CanStatus(None, 'SELECTED' if selected else 'NOT SELECTED',
                     detail+'. '+_flags(sample, 'uart')+'. Command UART; physical connection is not reported.', False, selected)
