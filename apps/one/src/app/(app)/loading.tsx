import { Page } from "~/shell/page";
import { GlassPanel } from "~/ui/glass-panel";
import { Skeleton, SkeletonRows } from "~/ui/skeleton";

/**
 * Shown the moment a menu link is pressed, while the next screen is fetched: a gold line draws across the top
 * at once, and after a short pause (so quick navigations never flash) the page takes its usual shape in
 * skeleton form: header, a row of figures, then the work area. Announced once for assistive technology.
 */
export default function AppLoading() {
  return (
    <>
      <div className="lk-route-progress" aria-hidden="true" />
      <Page className="lk-route-loading">
        <p className="lk-sr-only" role="status">
          Loading
        </p>
        <header className="page-head" aria-hidden="true">
          <div className="page-head-row">
            <div className="page-head-text flex flex-col gap-3">
              <Skeleton width={120} height={12} />
              <Skeleton width="min(420px, 70%)" height={30} />
              <Skeleton width="min(560px, 90%)" height={14} />
            </div>
          </div>
        </header>
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4" aria-hidden="true">
          {[0, 1, 2, 3].map((index) => (
            <GlassPanel key={index} className="flex flex-col gap-3">
              <Skeleton width="45%" />
              <Skeleton width="35%" height={28} />
            </GlassPanel>
          ))}
        </div>
        <GlassPanel padding="none" className="overflow-hidden" aria-hidden="true">
          <SkeletonRows rows={7} columns={4} />
        </GlassPanel>
      </Page>
    </>
  );
}
