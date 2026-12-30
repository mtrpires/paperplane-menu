/* SPDX-License-Identifier: GPL-3.0-or-later */
/* PaperPlane: pure state machine for ports-only L3+R3 virtual mouse mode. */
#include "portmouse_logic.h"

#include <math.h>
#include <string.h>

void pp_pm_init(struct pp_pm_state *s)
{
	memset(s, 0, sizeof *s);
}

float pp_pm_norm_axis_cal(int val, int amin, int amax, int center)
{
	if (amax <= amin) return 0.0f;
	float mid = 0.5f * (float)(amin + amax);
	float half = 0.5f * (float)(amax - amin);
	float c = (float)center;
	/* Ignore bogus resting centers (e.g. stick held deflected at startup). */
	if (fabsf(c - mid) > 0.35f * half) c = mid;
	float v;
	if ((float)val >= c) {
		float span = (float)amax - c;
		v = span > 0.0f ? ((float)val - c) / span : 0.0f;
	} else {
		float span = c - (float)amin;
		v = span > 0.0f ? ((float)val - c) / span : 0.0f;
	}
	if (v < -1.0f) return -1.0f;
	if (v > 1.0f) return 1.0f;
	return v;
}

float pp_pm_norm_axis(int val, int amin, int amax)
{
	return pp_pm_norm_axis_cal(val, amin, amax, (amin + amax) / 2);
}

static float curve(float v, float dz)
{
	float av = fabsf(v);
	if (av <= dz) return 0.0f;
	float t = (av - dz) / (1.0f - dz);
	if (t > 1.0f) t = 1.0f;
	return (v < 0.0f ? -1.0f : 1.0f) * t * t;
}

static void sync_buttons(struct pp_pm_state *s, int nl, int nr, int nm, struct pp_pm_step *out)
{
	if (nl != s->out_left) { s->out_left = nl; out->left_changed = 1; out->left = nl; }
	if (nr != s->out_right) { s->out_right = nr; out->right_changed = 1; out->right = nr; }
	if (nm != s->out_middle) { s->out_middle = nm; out->middle_changed = 1; out->middle = nm; }
}

static int any_button_held(const struct pp_pm_state *s)
{
	return s->l3 || s->r3 || s->start || s->select || s->fn ||
	       s->btn_a || s->btn_b || s->btn_x ||
	       s->btn_l1 || s->btn_r1 || s->btn_l2 || s->btn_r2 ||
	       s->dpad_x || s->dpad_y;
}

void pp_pm_step(struct pp_pm_state *s, uint64_t now_ms, struct pp_pm_step *out)
{
	memset(out, 0, sizeof *out);

	/* Global port-quit combo: hold Start+Select or FN+Start for PP_PM_QUIT_HOLD_MS. */
	int quit_combo = (s->start && s->select) || (s->fn && s->start);
	if (quit_combo) {
		if (!s->quit_fired) {
			if (!s->quit_since_ms) s->quit_since_ms = now_ms ? now_ms : 1;
			else if (now_ms >= s->quit_since_ms && now_ms - s->quit_since_ms >= PP_PM_QUIT_HOLD_MS) {
				s->quit_fired = 1;
				s->quit_since_ms = 0;
				out->quit_port = 1;
				if (s->active) {
					s->active = 0;
					s->grab_pending = 0;
					s->grab_since_ms = 0;
					s->acc_x = s->acc_y = 0.0f;
					out->toggled_off = 1;
					sync_buttons(s, 0, 0, 0, out);
				}
			}
		}
		return;
	}
	s->quit_since_ms = 0;
	s->quit_fired = 0;

	if (s->l3 && s->r3) {
		if (!s->combo_latched) {
			if (!s->combo_since_ms) s->combo_since_ms = now_ms ? now_ms : 1;
			else if (now_ms >= s->combo_since_ms && now_ms - s->combo_since_ms >= PP_PM_HOLD_MS) {
				s->combo_latched = 1;
				s->combo_since_ms = 0;
				s->active = !s->active;
				s->acc_x = s->acc_y = 0.0f;
				if (s->active) {
					s->grab_pending = 1;
					s->grab_since_ms = now_ms ? now_ms : 1;
					out->toggled_on = 1;
				} else {
					s->grab_pending = 0;
					s->grab_since_ms = 0;
					out->toggled_off = 1;
					sync_buttons(s, 0, 0, 0, out);
				}
				return;
			}
		}
	} else {
		s->combo_since_ms = 0;
		s->combo_latched = 0;
	}

	if (!s->active) return;

	/* Defer EVIOCGRAB until buttons/d-pad are released so the game never sees stuck inputs. */
	if (s->grab_pending) {
		if (!any_button_held(s) ||
		    (now_ms >= s->grab_since_ms && now_ms - s->grab_since_ms >= PP_PM_GRAB_FALLBACK_MS)) {
			s->grab_pending = 0;
			s->grab_since_ms = 0;
			s->acc_x = s->acc_y = 0.0f;
			out->grab_now = 1;
		}
		return;
	}

	float scale = 1.0f;
	if (s->btn_l2) scale *= PP_PM_SLOW_SCALE;
	if (s->btn_r2) scale *= PP_PM_FAST_SCALE;

	float vx = curve(s->lx, PP_PM_DZ_MOVE) * PP_PM_MAX_PX * scale;
	float vy = curve(s->ly, PP_PM_DZ_MOVE) * PP_PM_MAX_PX * scale;
	if (s->dpad_x) vx += (float)s->dpad_x * (s->btn_l2 ? 1.0f : 2.0f);
	if (s->dpad_y) vy += (float)s->dpad_y * (s->btn_l2 ? 1.0f : 2.0f);

	s->acc_x += vx;
	s->acc_y += vy;
	int dx = (int)s->acc_x;
	int dy = (int)s->acc_y;
	s->acc_x -= (float)dx;
	s->acc_y -= (float)dy;
	out->dx = dx;
	out->dy = dy;

	float sx = curve(s->rx, PP_PM_DZ_SCROLL);
	float sy = curve(s->ry, PP_PM_DZ_SCROLL);
	if ((sx != 0.0f || sy != 0.0f) && now_ms >= s->last_scroll_ms + PP_PM_SCROLL_MS) {
		s->last_scroll_ms = now_ms;
		/* Pushing right stick UP is negative ABS_RY -> Linux REL_WHEEL +1 (scroll up). */
		if (fabsf(sy) >= fabsf(sx)) out->wheel_y = sy < 0.0f ? 1 : -1;
		else out->wheel_x = sx > 0.0f ? 1 : -1;
	}

	sync_buttons(s,
	             (s->btn_a || s->btn_l1) ? 1 : 0,
	             (s->btn_b || s->btn_r1) ? 1 : 0,
	             s->btn_x ? 1 : 0,
	             out);
}
