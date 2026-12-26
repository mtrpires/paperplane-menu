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

	/* L3+R3 hold shorter than 600ms does not toggle */
	s.l3 = s.r3 = 1;
	pp_pm_step(&s, 1000, &o);
	CHECK(!s.active && !o.toggled_on);
	pp_pm_step(&s, 1500, &o);
	CHECK(!s.active && !o.toggled_on);

	/* Holding past 600ms toggles ON and latches until released */
	pp_pm_step(&s, 1600, &o);
	CHECK(s.active && o.toggled_on);
	pp_pm_step(&s, 2500, &o);
	CHECK(s.active && !o.toggled_off);

	/* Release L3+R3 clears latch */
	s.l3 = s.r3 = 0;
	pp_pm_step(&s, 2600, &o);
	CHECK(s.active);

	/* Deadzone ignores small drift */
	s.lx = 0.10f;
	s.ly = -0.10f;
	pp_pm_step(&s, 2616, &o);
	CHECK(o.dx == 0 && o.dy == 0);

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

	/* Start+Select exits Mouse Mode and releases all held buttons */
	s.start = s.select = 1;
	pp_pm_step(&s, 2964, &o);
	CHECK(!s.active && o.toggled_off);
	CHECK(o.left_changed && o.left == 0);
	CHECK(o.right_changed && o.right == 0);
	CHECK(o.middle_changed && o.middle == 0);
}
