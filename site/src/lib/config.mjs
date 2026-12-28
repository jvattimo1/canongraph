// Site configuration: site.config.json, overridable from the environment (CI, forks, previews).
import file from "../../site.config.json" with { type: "json" };
const env = process.env;
const bool = (v, d) => (v === undefined || v === "" ? d : /^(1|true|yes)$/i.test(v));

export const config = {
  owner: env.SITE_OWNER || file.owner,
  repo: env.SITE_REPO || file.repo,
  domain: env.SITE_DOMAIN !== undefined ? env.SITE_DOMAIN : file.domain,
  feedbackEmail: file.feedbackEmail || "",
  notarized: bool(env.SITE_NOTARIZED, !!file.notarized),
  feed: file.feed || "latest.json",
  fallbackVersion: file.fallbackVersion || "",
};

// A custom domain serves from "/"; without one, GitHub Pages serves a project site from /<repo>/.
export const site = config.domain ? `https://${config.domain}` : `https://${config.owner}.github.io`;
export const base = config.domain ? "/" : `/${config.repo}/`;
export const releasesUrl = `https://github.com/${config.owner}/${config.repo}/releases`;
export const latestUrl = `${releasesUrl}/latest`;
