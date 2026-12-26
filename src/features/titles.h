/* SPDX-License-Identifier: GPL-3.0-or-later */
/* PaperPlane menu: the real names of a system's games (PP_SYS_F_TITLES: Arcade, Neo Geo), from the folder's
 * gamelist.xml, and its BIOS and device sets left off the list. No display, no threads. */
#ifndef PP_TITLES_H
#define PP_TITLES_H

#include <stddef.h>
#include "listing.h"

struct pp_system;

#define PP_TITLE_MAX 128 /* bytes of a name kept, never cut inside a character */

/* Takes the BIOS and device sets out of l, gives each file the name dir/gamelist.xml has for it, and sorts l by the
 * names shown. A missing or refused gamelist.xml names nothing. Returns how many files got a name. */
size_t pp_titles_apply(const char *dir, struct pp_listing *l);

/* 1 when file (any case, its extension aside) is a known arcade BIOS or device set. */
int pp_titles_is_bios(const char *file);

/* The name the lists show for rom, a game's full path, into out (more than PP_TITLE_MAX bytes): its gamelist.xml name
 * for a system with PP_SYS_F_TITLES, else its file name without the extension. *keep holds the last folder's
 * gamelist.xml between calls (NULL at first, pp_titles_free at the end): many games of one folder read it once. */
struct pp_titles;
void pp_title_shown(struct pp_titles **keep, const struct pp_system *sys, const char *rom, char *out, size_t cap);
void pp_titles_free(struct pp_titles *t);

#endif
