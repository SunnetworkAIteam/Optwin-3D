// Entry point: wires the modules together, loads the app state and opens the page in the address bar.
import { api } from "./core/api.js";
import { $ } from "./core/dom.js";
import { route } from "./core/router.js";
import { S, session, viewer } from "./core/state.js";
import { refresh } from "./features/boards.js";
import "./features/board-view.js";
import { openChat } from "./features/chats.js";
import { loadStatus } from "./features/settings.js";
import "./features/explore.js";
import "./features/splash.js";
import "./features/tabs.js";
import "./features/uploads.js";
import "./pages/admin.js";
import "./pages/bom.js";
import "./pages/compare.js";
import "./pages/inspect.js";
import "./pages/metrics.js";
import "./pages/part.js";
import "./panels/library.js";
import "./twin/layers.js";
import { pick } from "./twin/modes.js";

viewer.onPick = (id) => pick(id);

// the role badge shrinks to its icon while a page is scrolled, so it never covers data
(async () => {
  try {
    await loadStatus();
    S.lib = await api("/api/library");
    await refresh();
    session.save();
    await openChat(session.id);
    await route();
  } catch (e) {
    console.error(e);
  } finally {
    $("#boot").remove();
  }
})();
