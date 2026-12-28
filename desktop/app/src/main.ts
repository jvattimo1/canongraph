import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/skins.css";
import { mount } from "svelte";
import App from "./App.svelte";
import MeetingOffer from "./components/MeetingOffer.svelte";
import RecorderBar from "./components/RecorderBar.svelte";

// The call offer and the floating recorder bar (cg212) are their own small windows: each loads the
// same page and shows only itself.
const q = new URLSearchParams(location.search);
const page = q.has("offer") ? MeetingOffer : q.has("recorder-bar") ? RecorderBar : App;
const app = mount(page, { target: document.getElementById("app")! });
export default app;
