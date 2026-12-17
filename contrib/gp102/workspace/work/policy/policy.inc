/* PROM BIT P v2 offsets include the PCI expansion image. Only decode the
 * observed v30 policy and v50 clock layout on this subsystem. Keep rated
 * power separate from an active limit. All PROM reads occur at attach. */
static int limits_uw[3], profile = -1;
static bool have_fll;
static u16 nominal[4][3];
static int state_id[4];
static u32 prom32(u32 off)
{
	u32 shift = (off & 3) * 8;
	u32 v = readl(bar + 0x300000 + (off & ~3U));
	if (!shift)
		return v;
	return (v >> shift) | (readl(bar + 0x300004 + (off & ~3U)) << (32 - shift));
}
static void read_policy(void)
{
	u32 t = 0x303ec, p = t + 38 + 2 * 46;
	u32 lo, rated, hi;
	int i;
	if (prom32(0x31a) == 0x1fbec && prom32(t) == 0x142e2630 &&
	    ((prom32(t + 8) >> 16) & 255) == 2 && (prom32(p) & 0xffff) == 0x21) {
		lo = prom32(p + 2);
		rated = prom32(p + 6);
		hi = prom32(p + 10);
		if (lo && lo <= rated && rated <= hi && hi <= 500000) {
			limits_uw[0] = lo * 1000;
			limits_uw[1] = rated * 1000;
			limits_uw[2] = hi * 1000;
		}
	}
	t = 0x2d855;
	if (prom32(0x2ee) != 0x1d055 || prom32(t) != 0x04030a50 ||
	    (prom32(t + 4) & 0xffff) != 0x0906 || prom32(0x755c) != 0x090f0610)
		return;
	for (i = 0; i < 8; ++i) {
		u32 f = 0x7562 + 15*i;
		if ((prom32(f) & 255) != 1 || (prom32(f+7) & 31) != 16 ||
		    (prom32(f+11) & 65535) != 405)
			return;
	}
	for (i = 0; i < 4; ++i) {
		u32 row = t + 10 + 57*i;
		int level = prom32(row) & 255;
		if (level > 15)
			return;
		state_id[i] = 15 - level;
		nominal[i][0] = prom32(row+3) & 0x3fff;
		nominal[i][1] = prom32(row+9) & 0x3fff;
		nominal[i][2] = prom32(row+21) & 0x3fff;
	}
	have_fll = true;
}
/* Requested frequencies only. No claim that a PMU selected this state.
 * Require all six GPC requests plus XBAR and SYS to match one row. */
static int match_profile(void)
{
	u32 mhz[3] = {0};
	int i, match = -1;
	if (!have_fll)
		return -1;
	for (i = 0; i < 8; ++i) {
		u32 pos = i < 6 ? 0x1e0200 + 0x400*i : i == 6 ? 0x136400 : 0x136e00;
		u32 ctrl = readl(bar + pos), v = readl(bar + pos + 0x58);
		u32 freq = ((v >> 4) & 511) * 405 / 16;
		if (ctrl == ~0U || !(ctrl & 1) || v == ~0U || v >> 20 == 0xbad ||
		    !(v & 4) || !freq || (i && i < 6 && mhz[0] != freq))
			return -1;
		mhz[i < 6 ? 0 : i - 5] = freq;
	}
	for (i = 0; i < 4; ++i) {
		if (mhz[0] != nominal[i][0] || mhz[1] != nominal[i][1] ||
		    mhz[2] != nominal[i][2])
			continue;
		if (match >= 0)
			return -1;
		match = state_id[i];
	}
	return match;
}
