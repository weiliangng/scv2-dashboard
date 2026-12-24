"""Present firmware CAN evidence; never re-time CAN packets on the PC clock."""
from dataclasses import dataclass


FEEDBACK_NAMES = ('Link/source unavailable', 'Fresh feedback', 'Startup default',
                  'Command stale: holding budget', 'Energy intentionally disabled',
                  'Command explicitly disabled')


def feedback_text(phase):
    return FEEDBACK_NAMES[phase] if isinstance(phase, int) and 0 <= phase < len(FEEDBACK_NAMES) else 'Unknown feedback state'


@dataclass(frozen=True)
class CanStatus:
    link: bool | None
    short: str
    detail: str
    warning: bool = False


def can_status(sample, fresh=True):
    if not sample or not fresh:
        return CanStatus(None, 'UNKNOWN', 'Board telemetry unavailable / stale')
    modern = 'can_link' in sample
    link = bool(sample.get('can_link', sample.get('can_bus', 0)))
    evidence = 'Link healthy (board RX/ACK evidence)' if modern else 'RX activity (legacy firmware; ACK health unavailable)'
    if not link:
        return CanStatus(False, 'NO LINK' if modern else 'NO RX',
                         'No healthy CAN link reported by board' if modern else 'No recent CAN RX reported; ACK health unavailable')
    # feedback is the selected-source policy, not necessarily the CAN policy.
    if sample.get('decision') == 4 and 'feedback' in sample:
        phase = sample['feedback']
        short = {0: 'SOURCE UNAVAILABLE', 1: 'P/E FRESH', 2: 'AWAITING COMMAND',
                 3: 'HOLDING BUDGET', 4: 'ENERGY OFF', 5: 'COMMAND OFF'}.get(phase, 'STATE UNKNOWN')
        detail = feedback_text(phase)
        warning = phase not in (1, 4, 5)
    else:
        # Other selected inputs must not override the independently reported CAN fields.
        seen = bool(sample.get('can_p_valid') and sample.get('can_swen_valid'))
        current = bool(sample.get('can_p_fresh') and sample.get('can_swen_fresh'))
        if seen and not sample.get('can_swen'):
            short, detail, warning = 'COMMAND OFF', 'Command explicitly disabled', False
        elif not seen:
            short, detail, warning = 'AWAITING COMMAND', 'No valid CAN command reported', True
        elif not current:
            short, detail, warning = 'COMMAND STALE', 'CAN command stale (board freshness flags)', True
        elif sample.get('can_e_disabled'):
            short, detail, warning = 'ENERGY OFF', 'Energy intentionally disabled', False
        elif sample.get('can_e_valid') and sample.get('can_e_fresh'):
            short, detail, warning = 'P/E FRESH', 'Fresh CAN power and energy', False
        else:
            short, detail, warning = 'P/E UNAVAILABLE', 'CAN power/energy unavailable', True
    age = sample.get('cmd_age_ms')
    age_text = 'never received' if age == 0xffffffff else f'{age} ms old' if age is not None else 'age not reported'
    return CanStatus(True, short, f'{evidence}; {detail}. CAN command {age_text}.', warning)
