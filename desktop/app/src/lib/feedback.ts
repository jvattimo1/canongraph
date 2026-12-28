// "Send feedback" opens a page of the website in the person's own browser. The page holds the ways to reach us,
// so they can change without an app update. Nothing is sent from here; the address carries the app's version only.
import { APP_VERSION } from "./about";

export const FEEDBACK_PAGE = "https://canongraph.net/feedback/";
export const FEEDBACK_EMAIL = "canongraphai@gmail.com";

export const feedbackUrl = (version: string = APP_VERSION): string => `${FEEDBACK_PAGE}?v=${encodeURIComponent(version)}`;
