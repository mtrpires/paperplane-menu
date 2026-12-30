/* SPDX-License-Identifier: GPL-3.0-or-later */
/* PaperPlane: pure state machine for ports-only L3+R3 virtual mouse mode. */
#ifndef PP_PORTMOUSE_LOGIC_H
#define PP_PORTMOUSE_LOGIC_H

#include <stdint.h>

#define PP_PM_HOLD_MS          600u
#define PP_PM_QUIT_HOLD_MS     800u
#define PP_PM_GRAB_FALLBACK_MS 1500u
#define PP_PM_TICK_MS          16u
#define PP_PM_DZ_MOVE          0.18f
#define PP_PM_DZ_SCROLL        0.30f
#define PP_PM_MAX_PX           10.0f
#define PP_PM_SLOW_SCALE       0.40f
#define PP_PM_FAST_SCALE       2.00f
#define PP_PM_SCROLL_MS        90u

struct pp_pm_state {
	int active;
	int grab_pending;
	uint64_t grab_since_ms;
	int l3, r3, combo_latched;
	uint64_t combo_since_ms;
	int start, select, fn;
	uint64_t quit_since_ms;
	int quit_fired;
	int btn_a, btn_b, btn_x, btn_l1, btn_r1, btn_l2, btn_r2;
	int dpad_x, dpad_y; /* -1, 0, 1 */
	float lx, ly, rx, ry; /* normalized -1.0 .. +1.0 */
	float acc_x, acc_y;
	uint64_t last_scroll_ms;
	int out_left, out_right, out_middle;
};

struct pp_pm_step {
	int toggled_on;
	int toggled_off;
	int grab_now;
	int quit_port;
	int dx, dy;
	int wheel_x, wheel_y; /* Linux REL_HWHEEL / REL_WHEEL (+1 = up) */
	int left_changed, left;
	int right_changed, right;
	int middle_changed, middle;
};

void pp_pm_init(struct pp_pm_state *s);
float pp_pm_norm_axis(int val, int amin, int amax);
float pp_pm_norm_axis_cal(int val, int amin, int amax, int center);
void pp_pm_step(struct pp_pm_state *s, uint64_t now_ms, struct pp_pm_step *out);

#endif
