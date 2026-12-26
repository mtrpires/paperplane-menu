/* SPDX-License-Identifier: GPL-3.0-or-later */
/* PaperPlane menu: the real names of a system's games, and its BIOS sets left out (titles.h). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include "ss_gamelist.h"
#include "systems.h"
#include "titles.h"

/* BIOS and device sets of MAME and FinalBurn Neo, by file name without the extension, in strcasecmp's order. */
static const char *const not_games[] = {
	"acpsx", "ar_bios", "atarisy1", "awbios", "bios", "bubsys", "cchip", "cdibios",
	"channelf", "coh1000a", "coh1000c", "coh1000e", "coh1000t", "coh1000w", "coh1001l",
	"coh1002e", "coh1002m", "coh1002v", "coh3002c", "coh3002t", "cpzn1", "cpzn2",
	"crysbios", "cvs", "decocass", "f355bios", "f355dlx", "galgbios", "gq863", "hng64",
	"hod2bios", "isgsm", "iteagle", "konamigv", "konamigx", "kviper", "macsbios",
	"maxaflex", "megaplay", "megatech", "naomi", "naomi2", "naomigd", "neogeo", "nss",
	"pgm", "playch10", "psarc95", "qsound", "segabill", "skns", "stvbios", "sys246", "sys256",
	"sys573", "taitofx1", "taitogn", "tourvis", "tps", "zn1", "zn2",
};

static int name_cmp(const void *pa, const void *pb)
{
	return strcasecmp(*(const char *const *)pa, *(const char *const *)pb);
}

int pp_titles_is_bios(const char *file)
{
	char stem[64];
	const char *key = stem;
	const size_t n = pp_name_shown(file);
	if (!n || n >= sizeof stem) return 0;
	memcpy(stem, file, n);
	stem[n] = 0;
	return bsearch(&key, not_games, sizeof not_games / sizeof not_games[0], sizeof not_games[0], name_cmp) != NULL;
}

/* Game i's name in g into out (cap over PP_TITLE_MAX): without white space at its ends, at most PP_TITLE_MAX bytes and
 * never cut inside a character. Its length, 0 for none. */
static size_t title_at(const struct gamelist *g, int i, char *out, size_t cap)
{
	size_t n = gl_value(g, i, "name", out, cap);
	if (!n) return 0;
	const size_t skip = strspn(out, " \t\r\n");
	memmove(out, out + skip, n - skip + 1);
	n -= skip;
	if (n > PP_TITLE_MAX) {
		n = PP_TITLE_MAX;
		while (n && ((unsigned char)out[n] & 0xC0) == 0x80) n--;
	}
	while (n && strchr(" \t\r\n", out[n - 1])) n--;
	out[n] = 0;
	return n;
}

struct ref {
	const char *path;
	int i;
};

static int ref_cmp(const void *pa, const void *pb)
{
	return strcasecmp(((const struct ref *)pa)->path, ((const struct ref *)pb)->path);
}

size_t pp_titles_apply(const char *dir, struct pp_listing *l)
{
	size_t n = 0, named = 0, used = 1, cap = 4096;
	for (size_t i = 0; i < l->count; i++)
		if (l->items[i].is_dir || !pp_titles_is_bios(l->pool + l->items[i].off)) l->items[n++] = l->items[i];
	l->count = n;
	char path[4096], name[PP_TITLE_MAX * 2];
	struct gamelist g;
	if (!n || snprintf(path, sizeof path, "%s/gamelist.xml", dir) >= (int)sizeof path || gl_load(&g, path) != 0) return 0;
	struct ref *refs = g.n ? malloc((size_t)g.n * sizeof *refs) : NULL;
	char *titles = refs ? malloc(cap) : NULL;
	if (titles) {
		titles[0] = 0; /* offset 0: no name */
		for (int i = 0; i < g.n; i++) refs[i] = (struct ref){ g.games[i].path, i };
		qsort(refs, (size_t)g.n, sizeof *refs, ref_cmp);
	}
	for (size_t i = 0; titles && i < n; i++) {
		struct pp_item *it = &l->items[i];
		const struct ref key = { l->pool + it->off, 0 };
		const struct ref *r = it->is_dir ? NULL : bsearch(&key, refs, (size_t)g.n, sizeof *refs, ref_cmp);
		const size_t len = r ? title_at(&g, r->i, name, sizeof name) : 0;
		if (!len) continue;
		if (used + len + 1 > cap) {
			char *more = realloc(titles, cap *= 2);
			if (!more) break; /* no memory: the rest by their file names */
			titles = more;
		}
		memcpy(titles + used, name, len + 1);
		it->title = (uint32_t)used;
		used += len + 1;
		named++;
	}
	free(refs);
	gl_free(&g);
	if (!named) {
		free(titles);
		return 0;
	}
	l->titles = titles;
	pp_listing_sort(l);
	return named;
}

struct pp_titles {
	char dir[4096];
	struct gamelist g; /* empty when the folder has none, or one that is refused */
};

void pp_titles_free(struct pp_titles *t)
{
	if (t) gl_free(&t->g);
	free(t);
}

/* The gamelist.xml of the folder rom[0..len), from *keep or read into it; NULL without memory. */
static const struct gamelist *list_of(struct pp_titles **keep, const char *rom, size_t len)
{
	struct pp_titles *t = *keep;
	if (t && strlen(t->dir) == len && !memcmp(t->dir, rom, len)) return &t->g;
	pp_titles_free(t);
	*keep = NULL;
	if (len >= sizeof t->dir || !(t = calloc(1, sizeof *t))) return NULL;
	memcpy(t->dir, rom, len);
	char path[sizeof t->dir + sizeof "/gamelist.xml"];
	snprintf(path, sizeof path, "%s/gamelist.xml", t->dir);
	gl_load(&t->g, path);
	*keep = t;
	return &t->g;
}

void pp_title_shown(struct pp_titles **keep, const struct pp_system *sys, const char *rom, char *out, size_t cap)
{
	const char *slash = strrchr(rom, '/'), *file = slash ? slash + 1 : rom;
	const struct gamelist *g = slash && (sys->flags & PP_SYS_F_TITLES) ? list_of(keep, rom, (size_t)(slash - rom)) : NULL;
	for (int i = 0; g && i < g->n; i++) {
		if (strcasecmp(g->games[i].path, file)) continue;
		if (title_at(g, i, out, cap)) return;
		break;
	}
	snprintf(out, cap, "%.*s", (int)pp_name_shown(file), file);
}
