"""Desktop telemetry schema, synchronized with docs/PROTOCOL.md and firmware."""

T2_EXTENSION_FIELDS = (
    'algo', 'feedback', 'held_budget_mW', 'pi_trim_mW', 'pi_z_mW',
    'learn_flags', 'map_ver', 'checkpoint_gen', 'gain_p_ppm', 'offset_p_uA',
    'gain_n_ppm', 'offset_n_uA', 'a_p_mcount', 'b_p_mcount', 'a_n_mcount',
    'b_n_mcount', 'windows_p', 'windows_n', 'learn_accept', 'learn_reject',
    'sigma_mJ', 'can_link', 'cmd_age_ms', 'controller_ms',
)
