// Shared app state, the current chat session and the main twin viewer.
import { TwinViewer } from "../twin/twin-viewer.js";
import { $ } from "./dom.js";

/** Everything the pages share: boards, the open board, the selected part, settings, the user... */
export const S = {
  boards: [],
  parts: [],
  current: null, // the open board's id
  data: null, // the open board's viewer data
  selected: null, // the selected part's id
  layer: "", // the overlay layer on the twin ("" = plain)
  settings: {},
  status: null,
  user: null,
  wanted: null, // a board being analysed that should open when it is ready
  lib: {},
  detail: null,
  bom: null,
  skus: [],
  cTab: "3d",
};

const SESSION_KEY = "optiq_session";
const newId = () => "s_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

/** The current saved-chat id, remembered in the browser so the last chat comes back. */
export const session = {
  id: (() => {
    try {
      return localStorage.getItem(SESSION_KEY) || newId();
    } catch (e) {
      return newId();
    }
  })(),
  save() {
    try {
      localStorage.setItem(SESSION_KEY, this.id);
    } catch (e) {}
  },
  start(id = newId()) {
    this.id = id;
    this.save();
  },
};

/** The main twin viewer. */
export const viewer = new TwinViewer($("#v3d"));
