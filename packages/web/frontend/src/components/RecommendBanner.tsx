/**
 * RecommendBanner — persistent warning shown at the top of the
 * RECOMMEND mode page.
 *
 * Why this is a banner and not a tooltip or footnote:
 *   * Verify and Recommend share visual structure (textarea +
 *     results), so users could mistake Recommend output for an
 *     evidence-grounded verdict. A loud banner that's always
 *     visible while in this mode prevents that.
 *   * Amber, not red — the mode is legitimate, just exploratory.
 *     Red would over-cry and train users to dismiss banners.
 *   * Always visible, not dismissible — sales-engineering folks
 *     come back to this mode periodically; "dismissed once means
 *     never again" misleads them on subsequent visits.
 */
import { useLanguage } from "@/i18n";

export function RecommendBanner() {
  const { t } = useLanguage();
  return (
    <div
      role="alert"
      className="banner-warning rounded flex items-start gap-3"
      data-testid="recommend-banner"
    >
      <div className="w-1 self-stretch bg-amber-500 rounded-l -mx-4 -my-2.5" />
      <div className="flex-1">
        <p className="font-medium">{t.recommend.bannerTitle}</p>
        <p className="mt-0.5 text-amber-800/90 text-xs">
          {t.recommend.bannerBody}
        </p>
      </div>
    </div>
  );
}
