"""WAM adapter: tested extension interfaces plus explicitly marked shadow/mock.

NO REAL WAM INFERENCE HAPPENS IN THIS PACKAGE. Shadow replays a pinned fixture,
mock injects programmable outcomes, and the HTTP adapter needs an endpoint that
this repository does not ship. Every action still passes the existing
SafetyLayer.admit() before any downstream use. See docs/evolution/WAM_INTEGRATION.md.
"""
