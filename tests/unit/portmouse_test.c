/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "portmouse_logic.h"
#include "unit.h"

void test_portmouse(void)
{
	struct pp_pm_state s;
	struct pp_pm_step o;
	pp_pm_init(&s);

	CHECK(pp_pm_norm_axis(0, -1800, 1800) == 0.0f);
	CHECK(pp_pm_norm_axis(1800, -1800, 1800) == 1.0f);
	CHECK(pp_pm_norm_axis(-1800, -1800, 1800) == -1.0f);

	/* Off-center resting ADC calibration (R36S reports ~415-422 vs nominal 512) */
	CHECK(pp_pm_norm_axis_cal(415, 0, 1023, 415) == 0.0f);
	{
		float jitter = pp_pm_norm_axis_cal(422, 0, 1023, 415);
		CHECK(jitter > 0.0f && jitter < PP_PM_DZ_MOVE);
	}
	/* Bogus center (>35% from midpoint) falls back to nominal midpoint */
	CHECK(pp_pm_norm_axis_cal(512, 0, 1023, 1000) < 0.01f && pp_pm_norm_axis_cal(512, 0, 1023, 1000) > -0.01f);

	/* L3+R3 hold shorter than 600ms does not toggle */
	s.l3 = s.r3 = 1;
	pp_pm_step(&s, 1000, &o);
	CHECK(!s.active && !o.toggled_on);
	pp_pm_step(&s, 1500, &o);
	CHECK(!s.active && !o.toggled_on);

	/* Holding past 600ms toggles ON and defers EVIOCGRAB until buttons release */
	pp_pm_step(&s, 1600, &o);
	CHECK(s.active && o.toggled_on && s.grab_pending && !o.grab_now);
	/* While buttons still held, mouse events are suppressed and grab remains pending */
	s.lx = 1.0f;
	s.btn_a = 1;
	pp_pm_step(&s, 1700, &o);
	CHECK(s.grab_pending && !o.grab_now && o.dx == 0 && !o.left_changed);
	s.btn_a = 0;
	s.lx = 0.0f;
	pp_pm_step(&s, 2500, &o);
	CHECK(s.active && !o.toggled_off && s.grab_pending && !o.grab_now);

	/* Release L3+R3 clears latch and triggers grab_now */
	s.l3 = s.r3 = 0;
	pp_pm_step(&s, 2600, &o);
	CHECK(s.active && !s.grab_pending && o.grab_now);

	/* Deadzone ignores small drift (including R36S off-center jitter and 0.25 scroll drift) */
	s.lx = 0.16f;
	s.ly = -0.16f;
	s.ry = -0.25f;
	pp_pm_step(&s, 2616, &o);
	CHECK(o.dx == 0 && o.dy == 0 && o.wheel_y == 0);
	s.ry = 0.0f;

	/* Full right moves positively; slow/fast scale properly */
	s.lx = 1.0f;
	s.ly = 0.0f;
	pp_pm_step(&s, 2632, &o);
	CHECK(o.dx == 10 && o.dy == 0);
	s.btn_l2 = 1;
	pp_pm_step(&s, 2648, &o);
	CHECK(o.dx == 4);
	s.btn_l2 = 0;
	s.btn_r2 = 1;
	pp_pm_step(&s, 2664, &o);
	CHECK(o.dx == 20);
	s.btn_r2 = 0;
	s.lx = 0.0f;

	/* D-pad nudges cleanly */
	s.dpad_x = -1;
	s.dpad_y = 1;
	pp_pm_step(&s, 2680, &o);
	CHECK(o.dx == -2 && o.dy == 2);
	s.dpad_x = s.dpad_y = 0;

	/* Right stick scroll up (negative ABS_RY -> REL_WHEEL +1) */
	s.ry = -0.9f;
	pp_pm_step(&s, 2800, &o);
	CHECK(o.wheel_y == 1);
	pp_pm_step(&s, 2820, &o);
	CHECK(o.wheel_y == 0); /* rate-limited */
	s.ry = 0.0f;

	/* A and L1 share left button cleanly (drag safe) */
	s.btn_a = 1;
	pp_pm_step(&s, 2900, &o);
	CHECK(o.left_changed && o.left == 1);
	s.btn_l1 = 1;
	s.btn_a = 0;
	pp_pm_step(&s, 2916, &o);
	CHECK(!o.left_changed && s.out_left == 1);
	s.btn_r1 = 1;
	pp_pm_step(&s, 2932, &o);
	CHECK(o.right_changed && o.right == 1);
	s.btn_x = 1;
	pp_pm_step(&s, 2948, &o);
	CHECK(o.middle_changed && o.middle == 1);

	/* Start+Select tap keeps Mouse Mode active; holding >= 800ms fires quit_port and releases all held buttons */
	s.start = s.select = 1;
	pp_pm_step(&s, 2964, &o);
	CHECK(s.active && !o.toggled_off && !o.quit_port);
	pp_pm_step(&s, 3764, &o);
	CHECK(o.quit_port && !s.active && o.toggled_off);
	CHECK(o.left_changed && o.left == 0);
	CHECK(o.right_changed && o.right == 0);
	CHECK(o.middle_changed && o.middle == 0);

	/* Grab fallback timeout fires after 1500ms even if a button remains held */
	pp_pm_init(&s);
	s.l3 = s.r3 = 1;
	pp_pm_step(&s, 1000, &o);
	pp_pm_step(&s, 1600, &o);
	CHECK(s.active && s.grab_pending && !o.grab_now);
	s.l3 = 0;
	s.r3 = 0;
	s.btn_a = 1;
	pp_pm_step(&s, 3000, &o);
	CHECK(s.grab_pending && !o.grab_now);
	pp_pm_step(&s, 3100, &o);
	CHECK(!s.grab_pending && o.grab_now);

	/* Holding Start+Select >= 800ms fires global quit_port (short tap does not, and keeps Mouse Mode active) */
	pp_pm_init(&s);
	s.active = 1;
	s.btn_a = 1;
	s.out_left = 1;
	s.start = s.select = 1;
	pp_pm_step(&s, 1000, &o);
	CHECK(!o.quit_port && s.active && !o.toggled_off && !o.left_changed);
	pp_pm_step(&s, 1500, &o);
	CHECK(!o.quit_port && s.active && !o.toggled_off && !o.left_changed);
	s.start = s.select = 0;
	pp_pm_step(&s, 1600, &o);
	CHECK(!o.quit_port && s.active && !o.toggled_off);
	s.start = s.select = 1;
	pp_pm_step(&s, 2000, &o);
	CHECK(!o.quit_port && s.active && !o.toggled_off);
	pp_pm_step(&s, 2800, &o);
	CHECK(o.quit_port && !s.active && o.toggled_off && o.left_changed && o.left == 0);

	/* Releasing after quit_port resets quit_fired so another hold fires again */
	s.start = s.select = 0;
	pp_pm_step(&s, 2900, &o);
	CHECK(!s.quit_fired && !o.quit_port);
	s.start = s.select = 1;
	pp_pm_step(&s, 3000, &o);
	CHECK(!o.quit_port);
	pp_pm_step(&s, 3800, &o);
	CHECK(o.quit_port && s.quit_fired);

	/* Holding FN+Start >= 800ms fires quit_port and exits Mouse Mode if active */
	pp_pm_init(&s);
	s.active = 1;
	s.out_left = 1;
	s.fn = s.start = 1;
	pp_pm_step(&s, 1000, &o);
	CHECK(!o.quit_port && s.active && !o.left_changed);
	pp_pm_step(&s, 1800, &o);
	CHECK(o.quit_port && !s.active && o.toggled_off && o.left_changed && o.left == 0);

	/* Holding FN+Start >= 800ms also fires quit_port when Mouse Mode is inactive */
	pp_pm_init(&s);
	s.fn = s.start = 1;
	pp_pm_step(&s, 1000, &o);
	CHECK(!o.quit_port);
	pp_pm_step(&s, 1800, &o);
	CHECK(o.quit_port && !s.active && !o.toggled_off);
}
