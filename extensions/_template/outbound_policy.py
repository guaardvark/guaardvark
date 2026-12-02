"""Optional: allow or refuse a connection the backend is about to open.

register(registry) runs once in the backend:
  registry.policy(name, fn)   fn(request) -> None to allow, or a sentence saying why not
  registry.OutboundRequest    (host, port, scheme, purpose)

Every registered policy must allow. Today the update check asks
(purpose "update-check", hosts api.github.com and github.com).
"""


def register(registry):
    """The template refuses nothing."""
