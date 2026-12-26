/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Unit tests: games' real names from gamelist.xml, and the BIOS sets left out (titles.h). */
#include "listing.h"
#include "systems.h"
#include "titles.h"
#include "unit.h"

static const char *shown(struct pp_titles **keep, unsigned flags, const char *file)
{
	static char out[PP_TITLE_MAX * 2];
	const struct pp_system sys = { .folder = "ARCADE", .flags = flags };
	char rom[600];
	snprintf(rom, sizeof rom, "%s/%s", g_dir, file);
	pp_title_shown(keep, &sys, rom, out, sizeof out);
	return out;
}

static void row(const struct pp_listing *l, size_t i, const char *want)
{
	size_t n = 0;
	const char *s = i < l->count ? pp_item_shown(l, &l->items[i], &n) : "";
	CHECK(n == strlen(want) && !memcmp(s, want, n));
}

void test_titles(void)
{
	static const char *const zip[] = { "zip", NULL };
	static const char *const files[] = { "zzz.zip", "aaa.zip", "bbb.zip", "neogeo.zip", "PGM.ZIP" };
	char before[sizeof g_dir], tmpl[] = "/tmp/pp-titles-XXXXXX", path[600], text[600], long_name[PP_TITLE_MAX];
	struct pp_titles *keep = NULL;
	struct pp_listing l;

	/* A set's name, in any case and with or without its extension; never a name that only starts with one. */
	CHECK(pp_titles_is_bios("neogeo.zip") && pp_titles_is_bios("NEOGEO.ZIP") && pp_titles_is_bios("pgm") &&
	      pp_titles_is_bios("qsound.zip"));
	CHECK(!pp_titles_is_bios("game.zip") && !pp_titles_is_bios("neogeomagic.zip") && !pp_titles_is_bios(""));

	memcpy(before, g_dir, sizeof before);
	CHECK(mkdtemp(tmpl) != NULL);
	snprintf(g_dir, sizeof g_dir, "%s", tmpl);
	for (size_t i = 0; i < sizeof files / sizeof files[0]; i++) puts_(files[i], "");
	puts_("gamelist.xml", "<?xml version=\"1.0\"?>\n<gameList>\n"
	                      "\t<game><path>./zzz.zip</path><name>  Alpha Game </name></game>\n"
	                      "\t<game><path>./AAA.ZIP</path><name>Zulu &amp; Friends</name></game>\n"
	                      "\t<game><path>./gone.zip</path><name>Not on the card</name></game>\n</gameList>\n");

	/* The list: the BIOS sets gone, sorted by what it shows; a game without a name by its file's. */
	CHECK_EQ(pp_list_dir(g_dir, zip, &l, NULL, NULL), 0);
	CHECK_EQ(l.count, 5);
	CHECK_EQ(pp_titles_apply(g_dir, &l), 2);
	CHECK_EQ(l.count, 3);
	row(&l, 0, "Alpha Game");
	row(&l, 1, "bbb");
	row(&l, 2, "Zulu & Friends");
	CHECK_STR(l.pool + l.items[0].off, "zzz.zip"); /* the file's own name is still what is opened */
	pp_listing_free(&l);

	/* One game's name, as the list shows it; the file's without the flag. */
	CHECK_STR(shown(&keep, PP_SYS_F_TITLES, "zzz.zip"), "Alpha Game");
	CHECK_STR(shown(&keep, PP_SYS_F_TITLES, "aaa.zip"), "Zulu & Friends");
	CHECK_STR(shown(&keep, PP_SYS_F_TITLES, "bbb.zip"), "bbb");
	CHECK_STR(shown(&keep, 0, "zzz.zip"), "zzz");

	/* The folder's gamelist.xml is read once: a changed one shows with a new keep only. A name longer than
	 * PP_TITLE_MAX is cut before the character that does not fit. */
	memset(long_name, 'a', sizeof long_name);
	long_name[sizeof long_name - 1] = 0;
	snprintf(text, sizeof text, "<gameList><game><path>./zzz.zip</path><name>%s\xc3\xa9 b</name></game></gameList>", long_name);
	puts_("gamelist.xml", text);
	CHECK_STR(shown(&keep, PP_SYS_F_TITLES, "zzz.zip"), "Alpha Game");
	pp_titles_free(keep);
	keep = NULL;
	CHECK_STR(shown(&keep, PP_SYS_F_TITLES, "zzz.zip"), long_name);
	pp_titles_free(keep);

	/* A refused gamelist.xml, then none: file names, the BIOS sets still gone. */
	for (int none = 0; none < 2; none++) {
		snprintf(path, sizeof path, "%s/gamelist.xml", g_dir);
		if (none) unlink(path);
		else puts_("gamelist.xml", "<gameList><game><path>./zzz.zip</path><name>Bad &nbsp;");
		CHECK_EQ(pp_list_dir(g_dir, zip, &l, NULL, NULL), 0);
		CHECK_EQ(pp_titles_apply(g_dir, &l), 0);
		CHECK(l.count == 3 && !l.titles);
		row(&l, 0, "aaa");
		row(&l, 2, "zzz");
		pp_listing_free(&l);
		keep = NULL;
		CHECK_STR(shown(&keep, PP_SYS_F_TITLES, "zzz.zip"), "zzz");
		pp_titles_free(keep);
	}

	for (size_t i = 0; i < sizeof files / sizeof files[0]; i++) {
		snprintf(path, sizeof path, "%s/%s", g_dir, files[i]);
		unlink(path);
	}
	CHECK_EQ(rmdir(g_dir), 0);
	memcpy(g_dir, before, sizeof before);
}
