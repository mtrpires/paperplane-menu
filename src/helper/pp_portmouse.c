/* SPDX-License-Identifier: GPL-3.0-or-later */
/* PaperPlane: ports-only L3+R3 stick-mouse helper (virtual /dev/uinput mouse). */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#include "portmouse_logic.h"
#include "version.h"

#define BITS_PER_L (8 * (int)sizeof(unsigned long))
#define NLONGS(n) (((n) + BITS_PER_L - 1) / BITS_PER_L)
#define TEST_BIT(a, b) (((a)[(b) / BITS_PER_L] >> ((b) % BITS_PER_L)) & 1UL)

static volatile sig_atomic_t g_stop;

static void on_sig(int sig)
{
	(void)sig;
	g_stop = 1;
}

static uint64_t now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

static void write_state(const char *path, int active)
{
	char tmp[520];
	snprintf(tmp, sizeof tmp, "%s.tmp", path);
	int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
	if (fd < 0) return;
	const char *txt = active ? "1\n" : "0\n";
	ssize_t n = write(fd, txt, 2);
	(void)n;
	close(fd);
	rename(tmp, path);
}

static void emit(int ufd, uint16_t type, uint16_t code, int32_t value)
{
	struct input_event ev;
	memset(&ev, 0, sizeof ev);
	ev.type = type;
	ev.code = code;
	ev.value = value;
	ssize_t n = write(ufd, &ev, sizeof ev);
	(void)n;
}

static void emit_syn(int ufd) { emit(ufd, EV_SYN, SYN_REPORT, 0); }

static int create_uinput_mouse(void)
{
	int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0) return -1;
	if (ioctl(fd, UI_SET_EVBIT, EV_KEY) < 0 ||
	    ioctl(fd, UI_SET_KEYBIT, BTN_LEFT) < 0 ||
	    ioctl(fd, UI_SET_KEYBIT, BTN_RIGHT) < 0 ||
	    ioctl(fd, UI_SET_KEYBIT, BTN_MIDDLE) < 0 ||
	    ioctl(fd, UI_SET_EVBIT, EV_REL) < 0 ||
	    ioctl(fd, UI_SET_RELBIT, REL_X) < 0 ||
	    ioctl(fd, UI_SET_RELBIT, REL_Y) < 0 ||
	    ioctl(fd, UI_SET_RELBIT, REL_WHEEL) < 0 ||
	    ioctl(fd, UI_SET_RELBIT, REL_HWHEEL) < 0) {
		close(fd);
		return -1;
	}
	struct uinput_setup us;
	memset(&us, 0, sizeof us);
	us.id.bustype = BUS_USB;
	us.id.vendor = 0x1d6b;
	us.id.product = 0x0002;
	us.id.version = 1;
	snprintf(us.name, sizeof us.name, "PaperPlane Port Mouse");
	if (ioctl(fd, UI_DEV_SETUP, &us) < 0 || ioctl(fd, UI_DEV_CREATE) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

struct axis_info {
	int ok, min, max, center;
};

static void calibrate_axes(int fd, struct axis_info ax[4])
{
	static const int codes[4] = { ABS_X, ABS_Y, ABS_RX, ABS_RY };
	for (int i = 0; i < 4; i++) {
		if (!ax[i].ok) continue;
		int mid = (ax[i].min + ax[i].max) / 2;
		float half = 0.5f * (float)(ax[i].max - ax[i].min);
		struct input_absinfo ai;
		memset(&ai, 0, sizeof ai);
		if (ioctl(fd, EVIOCGABS(codes[i]), &ai) == 0 &&
		    (float)(ai.value - mid) <= 0.35f * half &&
		    (float)(mid - ai.value) <= 0.35f * half) {
			ax[i].center = ai.value;
		} else {
			ax[i].center = mid;
		}
	}
}

static int open_gamepad(struct axis_info ax[4])
{
	DIR *d = opendir("/dev/input");
	if (!d) return -1;
	int found = -1;
	struct dirent *e;
	while ((e = readdir(d))) {
		if (strncmp(e->d_name, "event", 5) != 0) continue;
		char path[300];
		snprintf(path, sizeof path, "/dev/input/%s", e->d_name);
		int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0) continue;
		unsigned long ev[NLONGS(EV_MAX + 1)] = { 0 };
		unsigned long abs[NLONGS(ABS_MAX + 1)] = { 0 };
		unsigned long key[NLONGS(KEY_MAX + 1)] = { 0 };
		if (ioctl(fd, EVIOCGBIT(0, sizeof ev), ev) >= 0 &&
		    ioctl(fd, EVIOCGBIT(EV_ABS, sizeof abs), abs) >= 0 &&
		    ioctl(fd, EVIOCGBIT(EV_KEY, sizeof key), key) >= 0 &&
		    TEST_BIT(ev, EV_ABS) && TEST_BIT(ev, EV_KEY) &&
		    TEST_BIT(abs, ABS_X) && TEST_BIT(abs, ABS_Y) &&
		    TEST_BIT(key, BTN_EAST) && TEST_BIT(key, BTN_SOUTH)) {
			static const int codes[4] = { ABS_X, ABS_Y, ABS_RX, ABS_RY };
			for (int i = 0; i < 4; i++) {
				struct input_absinfo ai;
				memset(&ai, 0, sizeof ai);
				if (TEST_BIT(abs, codes[i]) && ioctl(fd, EVIOCGABS(codes[i]), &ai) == 0 && ai.maximum > ai.minimum) {
					ax[i].ok = 1;
					ax[i].min = ai.minimum;
					ax[i].max = ai.maximum;
					ax[i].center = (ai.minimum + ai.maximum) / 2;
				} else {
					ax[i].ok = 0;
				}
			}
			found = fd;
			break;
		}
		close(fd);
	}
	closedir(d);
	return found;
}

static int pgrp_alive(pid_t pgrp)
{
	DIR *d = opendir("/proc");
	if (!d) return kill(-pgrp, 0) == 0;
	int alive = 0;
	struct dirent *e;
	while ((e = readdir(d))) {
		char *end = NULL;
		long pid = strtol(e->d_name, &end, 10);
		if (pid <= 0 || !end || *end) continue;
		char path[64], buf[512];
		snprintf(path, sizeof path, "/proc/%ld/stat", pid);
		int fd = open(path, O_RDONLY | O_CLOEXEC);
		if (fd < 0) continue;
		ssize_t n = read(fd, buf, sizeof buf - 1);
		close(fd);
		if (n <= 0) continue;
		buf[n] = 0;
		char *rp = strrchr(buf, ')');
		if (!rp || rp[1] != ' ' || !rp[2]) continue;
		char st = rp[2];
		if (st == 'Z' || st == 'X') continue;
		char *p = rp + 4;
		(void)strtol(p, &p, 10); /* ppid */
		long pg = strtol(p, &p, 10);
		if (pg == (long)pgrp) {
			alive = 1;
			break;
		}
	}
	closedir(d);
	return alive;
}

static void apply_event(struct pp_pm_state *s, const struct axis_info ax[4], const struct input_event *ev)
{
	if (ev->type == EV_KEY) {
		int p = ev->value ? 1 : 0;
		switch (ev->code) {
		case BTN_EAST: s->btn_a = p; break;
		case BTN_SOUTH: s->btn_b = p; break;
		case BTN_NORTH: s->btn_x = p; break;
		case BTN_TL: s->btn_l1 = p; break;
		case BTN_TR: s->btn_r1 = p; break;
		case BTN_TL2: s->btn_l2 = p; break;
		case BTN_TR2: s->btn_r2 = p; break;
		case BTN_DPAD_LEFT: s->dpad_x = p ? -1 : (s->dpad_x < 0 ? 0 : s->dpad_x); break;
		case BTN_DPAD_RIGHT: s->dpad_x = p ? 1 : (s->dpad_x > 0 ? 0 : s->dpad_x); break;
		case BTN_DPAD_UP: s->dpad_y = p ? -1 : (s->dpad_y < 0 ? 0 : s->dpad_y); break;
		case BTN_DPAD_DOWN: s->dpad_y = p ? 1 : (s->dpad_y > 0 ? 0 : s->dpad_y); break;
		case BTN_SELECT:
		case BTN_TRIGGER_HAPPY1: s->select = p; break;
		case BTN_START:
		case BTN_TRIGGER_HAPPY2: s->start = p; break;
		case BTN_THUMBL:
		case BTN_TRIGGER_HAPPY3: s->l3 = p; break;
		case BTN_THUMBR:
		case BTN_TRIGGER_HAPPY4: s->r3 = p; break;
		case BTN_MODE:
		case BTN_TRIGGER_HAPPY5: s->fn = p; break;
		default: break;
		}
	} else if (ev->type == EV_ABS) {
		if (ev->code == ABS_X && ax[0].ok) s->lx = pp_pm_norm_axis_cal(ev->value, ax[0].min, ax[0].max, ax[0].center);
		else if (ev->code == ABS_Y && ax[1].ok) s->ly = pp_pm_norm_axis_cal(ev->value, ax[1].min, ax[1].max, ax[1].center);
		else if (ev->code == ABS_RX && ax[2].ok) s->rx = pp_pm_norm_axis_cal(ev->value, ax[2].min, ax[2].max, ax[2].center);
		else if (ev->code == ABS_RY && ax[3].ok) s->ry = pp_pm_norm_axis_cal(ev->value, ax[3].min, ax[3].max, ax[3].center);
		else if (ev->code == ABS_HAT0X) s->dpad_x = ev->value < 0 ? -1 : ev->value > 0 ? 1 : 0;
		else if (ev->code == ABS_HAT0Y) s->dpad_y = ev->value < 0 ? -1 : ev->value > 0 ? 1 : 0;
	}
}

int main(int argc, char **argv)
{
	if (argc > 1 && !strcmp(argv[1], "--version")) {
		puts(PP_VERSION_TEXT);
		return 0;
	}
	if (argc < 2) return 2;
	const char *state_path = argv[1];
	int ready_fd = argc >= 3 ? atoi(argv[2]) : -1;
	const char *pgid_path = argc >= 4 ? argv[3] : NULL;

	struct sigaction sa;
	memset(&sa, 0, sizeof sa);
	sa.sa_handler = on_sig;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);

	write_state(state_path, 0);

	struct axis_info ax[4];
	memset(ax, 0, sizeof ax);
	int pad_fd = open_gamepad(ax);
	int ufd = create_uinput_mouse();
	if (ready_fd >= 0) {
		char b = (pad_fd >= 0 && ufd >= 0) ? '1' : '0';
		ssize_t n = write(ready_fd, &b, 1);
		(void)n;
		close(ready_fd);
	}
	if (pad_fd < 0 || ufd < 0) {
		if (pad_fd >= 0) close(pad_fd);
		if (ufd >= 0) close(ufd);
		unlink(state_path);
		return 1;
	}

	calibrate_axes(pad_fd, ax);

	struct pp_pm_state st;
	pp_pm_init(&st);
	struct pollfd pfd = { .fd = pad_fd, .events = POLLIN };
	int grabbed = 0;

	while (!g_stop) {
		int timeout = (st.active || st.grab_pending || (st.l3 && st.r3) || (st.start && (st.select || st.fn)))
		              ? (int)PP_PM_TICK_MS : 100;
		int pr = poll(&pfd, 1, timeout);
		if (pr > 0 && (pfd.revents & POLLIN)) {
			struct input_event evs[32];
			ssize_t n;
			while ((n = read(pad_fd, evs, sizeof evs)) > 0) {
				int cnt = (int)(n / (ssize_t)sizeof evs[0]);
				for (int i = 0; i < cnt; i++) apply_event(&st, ax, &evs[i]);
			}
		} else if (pr > 0 && (pfd.revents & (POLLERR | POLLHUP | POLLNVAL))) {
			break;
		}

		struct pp_pm_step out;
		pp_pm_step(&st, now_ms(), &out);

		if (out.toggled_on) {
			write_state(state_path, 1);
			emit(ufd, EV_REL, REL_X, 1);
			emit_syn(ufd);
			emit(ufd, EV_REL, REL_X, -1);
			emit_syn(ufd);
		}
		if (out.grab_now) {
			calibrate_axes(pad_fd, ax);
			st.lx = st.ly = st.rx = st.ry = 0.0f;
			if (!grabbed && ioctl(pad_fd, EVIOCGRAB, 1) == 0) grabbed = 1;
		}
		if (out.left_changed) emit(ufd, EV_KEY, BTN_LEFT, out.left);
		if (out.right_changed) emit(ufd, EV_KEY, BTN_RIGHT, out.right);
		if (out.middle_changed) emit(ufd, EV_KEY, BTN_MIDDLE, out.middle);
		if (out.dx) emit(ufd, EV_REL, REL_X, out.dx);
		if (out.dy) emit(ufd, EV_REL, REL_Y, out.dy);
		if (out.wheel_y) emit(ufd, EV_REL, REL_WHEEL, out.wheel_y);
		if (out.wheel_x) emit(ufd, EV_REL, REL_HWHEEL, out.wheel_x);
		if (out.left_changed || out.right_changed || out.middle_changed ||
		    out.dx || out.dy || out.wheel_y || out.wheel_x) {
			emit_syn(ufd);
		}
		if (out.toggled_off) {
			write_state(state_path, 0);
			emit(ufd, EV_REL, REL_X, 0);
			emit_syn(ufd);
			if (grabbed) { ioctl(pad_fd, EVIOCGRAB, 0); grabbed = 0; }
		}
		if (out.quit_port) {
			long pg = 0;
			if (pgid_path && pgid_path[0]) {
				int gfd = open(pgid_path, O_RDONLY | O_CLOEXEC);
				if (gfd >= 0) {
					char buf[32] = "";
					ssize_t gn = read(gfd, buf, sizeof buf - 1);
					close(gfd);
					pg = gn > 0 ? strtol(buf, NULL, 10) : 0;
				}
			}
			if (pg > 1) {
				pid_t pgrp = (pid_t)pg;
				write_state(state_path, 0);
				if (grabbed) { ioctl(pad_fd, EVIOCGRAB, 0); grabbed = 0; }
				kill(-pgrp, SIGTERM);
				for (int i = 0; i < 20 && !g_stop; i++) {
					if (!pgrp_alive(pgrp)) break;
					usleep(100000);
				}
				if (pgrp_alive(pgrp)) kill(-pgrp, SIGKILL);
				break;
			}
			/* port-pgid is not written yet; let the next tick retry while held. */
			st.quit_fired = 0;
		}
	}

	if (st.out_left) emit(ufd, EV_KEY, BTN_LEFT, 0);
	if (st.out_right) emit(ufd, EV_KEY, BTN_RIGHT, 0);
	if (st.out_middle) emit(ufd, EV_KEY, BTN_MIDDLE, 0);
	emit_syn(ufd);
	write_state(state_path, 0);
	if (grabbed) ioctl(pad_fd, EVIOCGRAB, 0);
	ioctl(ufd, UI_DEV_DESTROY);
	close(ufd);
	close(pad_fd);
	unlink(state_path);
	return 0;
}
