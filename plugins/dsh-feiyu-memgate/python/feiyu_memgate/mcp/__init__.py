"""The Model Context Protocol entry: the memory as two tools over standard input and output.

    protocol.py   JSON-RPC and MCP over two byte streams (knows nothing about memory)
    tools.py      memgate_search and memgate_remember on top of a MemoryClient or LocalClient

`serve()` joins them; `feiyu-memgate mcp` is the command that calls it (docs/mcp.md). Standard library only.
"""
import time

from .protocol import Server
from .tools import MemoryTools, instructions

__all__ = ["serve", "Server", "MemoryTools"]

SERVER_NAME = "feiyu-memgate"
SERVER_TITLE = "Feiyu Memgate"


class LoggedTools:
    """A tool set that writes one line per call to `log`: the tool name, a status word and the milliseconds, and
    never a query, a memory or an argument. A name that is not one of the tools is logged as "unknown"."""

    def __init__(self, tools, log):
        self._tools = tools
        self._log = log
        self._names = {tool["name"] for tool in tools.list()}

    def list(self):
        return self._tools.list()

    def call(self, name, arguments):
        started = time.monotonic()
        status = "error"
        try:
            result = self._tools.run(name, arguments)
            status = result.status
            return result.text, result.is_error
        except KeyError:
            status = "unknown"
            raise
        except ValueError:
            status = "invalid"
            raise
        finally:
            self._log("mcp %s %s %dms" % (name if name in self._names else "unknown", status,
                                          (time.monotonic() - started) * 1000))


def serve(client, reader, writer, *, log, version, language="zh", tenant_id=None, speaker=None, context=None,
          recall_limit=8, read_only=False, cues=False, replaces=False, moods=False, bare_block=False,
          with_instructions=False,
          clock=None):
    """Serve the memory behind `client` over `reader` and `writer` (binary streams) until `reader` ends. `log`
    takes one line (the one line per tool call, and what the protocol layer has to say). Returns the Server, whose
    `broken` tells whether the output went away. Does not close the client."""
    options = {"language": language, "tenant_id": tenant_id, "speaker": speaker, "context": context,
               "recall_limit": recall_limit, "read_only": read_only, "cues": cues, "replaces": replaces,
               "moods": moods, "bare_block": bare_block}
    if clock is not None:
        options["clock"] = clock
    tools = LoggedTools(MemoryTools(client, **options), log)
    server = Server(tools, name=SERVER_NAME, title=SERVER_TITLE, version=version, log=log,
                    instructions=instructions(language, read_only) if with_instructions else None)
    server.serve(reader, writer)
    return server
