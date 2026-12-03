"""Hardware evidence admits a mask; it never supplies user approval for a job."""

from knxplain.i18n import t

# 0705: completed physical full-download/restart/readback trials (1.1.10).
# 07B0: real null job on 1.1.7, 24 Nov 2026 (job bdd000c1, A4). Sister masks have no hardware proof.
HARDWARE_PROVEN_MASKS = frozenset({0x0705, 0x07B0})
# Masks that may run a first hardware trial: a null job (image equals reading), decision E3.
TRIAL_MASKS = frozenset()


def require_trial_mask(app, download_mode='full'):
    """A first hardware trial binds to mask and mode (A5): a full null job on a mask that still waits for its
    hardware evidence, or a partial null job on a proven mask. Whether the device already proved the mode is
    checked by the caller (Programming.partial_evidence)."""
    mask = app.mask_version
    if mask in TRIAL_MASKS or (download_mode != 'full' and mask in HARDWARE_PROVEN_MASKS):
        return
    raise ValueError(t("A first hardware trial is not planned for mask 0x{mask}.", mask=f"{mask:04X}"))


def require_hardware_evidence(app, *, first_hardware_trial=False, download_mode='full'):
    from knxplain.products.application import management_model
    mask = app.mask_version
    if first_hardware_trial:
        return require_trial_mask(app, download_mode)
    if mask in HARDWARE_PROVEN_MASKS:
        return
    raise ValueError(
        t(
            "Real programming for mask 0x{mask} is not yet released: management model {model}; a hardware trial is "
            "missing.",
            mask=f"{mask:04X}",
            model=repr(management_model(app)),
        )
    )
