import type { APIRoute } from "astro";

const PAGES = ["", "download/", "docs/", "docs/use-with-your-ai/", "docs/privacy-and-data/", "docs/troubleshooting/", "feedback/", "changelog/", "privacy/", "license/", "acknowledgements/"];

export const GET: APIRoute = ({ site }) => {
  const base = import.meta.env.BASE_URL;
  const urls = PAGES.map((p) => `  <url><loc>${new URL(base + p, site).href}</loc></url>`).join("\n");
  return new Response(`<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`, {
    headers: { "Content-Type": "application/xml" },
  });
};
