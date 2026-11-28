"""Core memory: a few of the owner's memories that a host fetches once per conversation and always puts in
front of the chat model, whatever the current message looks like.

An optional feature: nothing here runs unless the configuration has a [standing] section.
Standard library only.
"""
from .engine import Standing
from .select import about_owner, choose
from .state import State

__all__ = ["Standing", "State", "about_owner", "choose"]
