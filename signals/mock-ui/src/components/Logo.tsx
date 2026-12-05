import { useComputedColorScheme } from '@mantine/core';

// The Tripwire logo (logo kit 90 sneaker with the "tripwire" wordmark): all white on dark backgrounds,
// in color on light ones, per the kit. The wordmark only exists as an image, so these are PNGs (900 px
// wide, sharp on 2x screens). Kit rule: the full logo is at least 150 px wide; below that, use the icon.
const HEIGHT_TO_WIDTH = 900 / 260;
export const MIN_LOGO_WIDTH = 150;

export default function Logo({ height = 44 }: { height?: number }) {
  const scheme = useComputedColorScheme('dark');
  // Relative paths resolve against <base> (index.html), so they work under /tripwire/ on AWS too.
  const src = scheme === 'dark' ? './tripwire-logo-white.png' : './tripwire-logo-color.png';
  return (
    <img src={src} alt="Tripwire" height={height} width={Math.round(height * HEIGHT_TO_WIDTH)}
      style={{ display: 'block' }} />
  );
}
