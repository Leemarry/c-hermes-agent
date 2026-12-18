export function parseDrawerLink(search: string, accessible: { id: string }[]) {
  const params = new URLSearchParams(search);
  const drawerId = params.get("drawer_id");
  if (!drawerId || params.getAll("drawer_id").length !== 1 || !accessible.some((d) => d.id === drawerId)) return null;
  const assets = params.getAll("asset_id");
  const pages = params.getAll("wiki_page_id");
  if (assets.length + pages.length !== 1 || !(assets[0] || pages[0])) return null;
  return { drawerId, assetId: assets[0] || null, pageId: pages[0] || null };
}
