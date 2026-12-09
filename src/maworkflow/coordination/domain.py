"""Optional structured domain-record backend.

The runner never depends on a particular domain model; teams keep domain state
in ordinary files unless a custom backend is plugged in.
"""


class Disabled:
    """No structured domain record; submissions become recorded, non-fatal errors."""

    def submit(self, root, role, result, candidate_digest=None):
        if 'scene_graph' in result or 'graph_review' in result:
            raise ValueError('domain_model is disabled; return no scene_graph or graph_review')

    def status(self, root, candidate_digest):
        return dict(status='disabled')

    def engineer_view(self, value):
        return value

    def private_file(self, path):
        return False


def load(kind='disabled'):
    """Return the domain-record backend named by configuration."""
    if kind is None or kind is False or kind in ('none', 'disabled'):
        return Disabled()
    raise ValueError('domain_model must be false or "disabled"; got ' + repr(kind))
