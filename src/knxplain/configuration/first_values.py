"""Parameter values of a device that was never programmed: the project draft wins, the product default fills the
rest."""
from knxplain.configuration.calculations import calculate_parameters
from knxplain.configuration.parameter_context import activation, contexts


def first_values(app, draft: dict[str, str]) -> dict[str, str]:
    """Draft values plus the product default (`reference_default`) of what the image needs.

    That is every parameter that is certainly active, and every selector a `choose` waits for, also a hidden one:
    ETS evaluates a choose with the default of a parameter nobody set. A default can decide the activation of other
    parameters, so the activation is recomputed after each round until no default is added. A parameter whose
    selector has no default stays unknown; the image reports it as a blocker instead of guessing a value.
    Hidden parameters that no choose reads get no value: the image skips them and the result stays small.
    """
    scopes = contexts(app)
    fields = {f['id']: f for scope in scopes for f in scope['fields']}
    values = dict(draft)
    while True:
        derived, _ = calculate_parameters(app, {}, values)
        states = activation(app, scopes, {**values, **derived})
        awaited = {dep for state in states.values() for dep in state['dependencies']}
        added = {
            key: field['reference_default']
            for key, field in fields.items()
            if key not in values
            and not field['fixed_selector']
            and field['reference_default'] is not None
            and (states.get(key, {}).get('active') is True or key in awaited)
        }
        if not added:
            return values
        values.update(added)
