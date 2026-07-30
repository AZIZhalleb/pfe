import pytest

from app.services.social_scrape import (
    _allowed_facebook_url,
    _facebook_post_urls_from_html,
    _facebook_url_host_alternatives,
    _is_facebook_group_non_member_href,
    _normalize_facebook_post_url,
    _post_preview_from_page_text,
    _preview_from_article_row,
    _public_facebook_post_url,
    _public_facebook_profile_url,
    _split_collapsed_author_comment,
    _watch_keywords_in_text,
    _watch_post_excerpt_from_page,
    _to_mobile_facebook_url,
    clean_facebook_watch_text,
    comment_is_from_post_author,
    filter_comments_with_usable_profile,
    filter_out_post_author_comments,
    filter_scraped_comment_blocks,
    selenium_comment_external_ref,
    selenium_author_profile_key,
    split_scraped_block_for_display,
)


CUSTOMER_COMMENT = "Ben Abdallah Nadine\n·\n6d\n3lh cnx ma9sousa mel sbh\nReply"
ORANGE_REPLY = "Orange\n·\n6d\n·\nAuthor\nعسلامة Ben Abdallah Nadine\nReply"
PROFILES = {
    selenium_author_profile_key("Ben Abdallah Nadine"): "https://www.facebook.com/ben.abdallah.nadine",
    selenium_author_profile_key("Orange"): "https://www.facebook.com/orange.tn",
}


def test_display_split_removes_facebook_timestamp():
    preview = split_scraped_block_for_display(CUSTOMER_COMMENT)

    assert preview.author == "Ben Abdallah Nadine"
    assert preview.body == "3lh cnx ma9sousa mel sbh"


def test_page_author_reply_is_detected_by_author_badge():
    assert comment_is_from_post_author(ORANGE_REPLY, "Orange", "Orange") is True


def test_customer_comments_remain_after_page_reply_filtering():
    kept = filter_out_post_author_comments(
        [CUSTOMER_COMMENT, ORANGE_REPLY], PROFILES, "Orange"
    )

    assert kept == [CUSTOMER_COMMENT]


def test_profile_filter_keeps_only_recontactable_authors():
    no_profile = "Unknown User\n·\n1h\nBonjour\nReply"

    kept = filter_comments_with_usable_profile(
        [CUSTOMER_COMMENT, no_profile], PROFILES
    )

    assert kept == [CUSTOMER_COMMENT]


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        ("facebook.com/orange.tn/posts/123", "https://facebook.com/orange.tn/posts/123"),
        ("  https://www.facebook.com/orange.tn/posts/123\u200b ", "https://www.facebook.com/orange.tn/posts/123"),
        ("//m.facebook.com/orange.tn/posts/123", "https://m.facebook.com/orange.tn/posts/123"),
    ],
)
def test_facebook_urls_are_normalized(raw_url, expected):
    assert _normalize_facebook_post_url(raw_url) == expected


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://www.facebook.com/orange.tn/posts/123", True),
        ("https://fb.watch/example", True),
        ("https://facebook.example.com/post", False),
        ("https://not-facebook.com/post", False),
    ],
)
def test_only_facebook_hosts_are_allowed(url, allowed):
    assert _allowed_facebook_url(url) is allowed


def test_comment_external_reference_is_stable_and_content_sensitive():
    first = selenium_comment_external_ref(CUSTOMER_COMMENT)

    assert first == selenium_comment_external_ref(CUSTOMER_COMMENT)
    assert first != selenium_comment_external_ref(CUSTOMER_COMMENT + " mis à jour")


def test_scraped_noise_and_duplicates_are_removed():
    blocks = [CUSTOMER_COMMENT, CUSTOMER_COMMENT, "Login"]

    assert filter_scraped_comment_blocks(blocks) == [CUSTOMER_COMMENT]


def test_public_post_permalink_is_extracted_without_tracking_parameters():
    assert _public_facebook_post_url(
        "https://www.facebook.com/orange.tn/posts/123456?comment_id=7&utm_source=test"
    ) == "https://www.facebook.com/orange.tn/posts/123456"


def test_group_post_urls_are_extracted_and_deduplicated_from_html():
    html = (
        r'{"url":"\/groups\/orange-group\/posts\/111"} '
        r'{"story_fbid":"222"} '
        r'?multi_permalinks=333 '
        r'{"url":"\/groups\/orange-group\/posts\/111"}'
    )

    assert _facebook_post_urls_from_html(
        html, "https://www.facebook.com/groups/orange-group"
    ) == [
        "https://www.facebook.com/groups/orange-group/posts/111",
        "https://www.facebook.com/groups/orange-group/posts/333",
        "https://www.facebook.com/groups/orange-group/posts/222",
    ]


def test_watch_keyword_matching_and_excerpt_are_case_insensitive():
    page = "Facebook\nOrange Tunisie propose une nouvelle offre internet.\nReply"

    assert _watch_keywords_in_text(page, ["orange", "5G", "Tunisie"]) == [
        "orange",
        "Tunisie",
    ]
    assert "Orange Tunisie" in _watch_post_excerpt_from_page(page, "orange")


def test_post_preview_is_parsed_before_comments():
    page = (
        "Orange's post\n"
        "Orange Tunisie lance une offre internet 5G pour les clients.\n"
        "Most relevant\n"
        "Aziz\n"
        "Très bien"
    )

    preview = _post_preview_from_page_text(page)

    assert preview is not None
    assert preview.author == "Orange"
    assert preview.body == "Orange Tunisie lance une offre internet 5G pour les clients."


def test_collapsed_split_dedupes_repeated_group_author_name():
    preview = _split_collapsed_author_comment("Lass Sassi Lass Sassi")

    assert preview.author == "Lass Sassi"
    assert preview.body != "Sassi"


def test_collapsed_split_repeated_name_keeps_real_body():
    preview = _split_collapsed_author_comment(
        "Lass Sassi Lass Sassi 🚨 Orange Tunisie c'est vraiment normal ? Zahrouni"
    )

    assert preview.author == "Lass Sassi"
    assert preview.body is not None
    assert "Orange Tunisie" in preview.body
    assert "Zahrouni" in preview.body


def test_group_fr_page_text_preview_without_english_marker():
    page = (
        "Mauvais Plan Tunisie\n"
        "Lass Sassi\n"
        "2h\n"
        "🚨 Orange Tunisie... c'est vraiment normal ?\n"
        "J'habite à Zahrouni - Ben Daha, dans une zone très fréquentée.\n"
        "Most relevant\n"
        "Aziz\n"
        "Idem chez moi"
    )

    preview = _post_preview_from_page_text(page)

    assert preview is not None
    assert preview.author == "Lass Sassi"
    assert preview.body is not None
    assert "Orange Tunisie" in preview.body
    assert "Zahrouni" in preview.body


def test_french_published_marker_is_recognized():
    page = (
        "Lass Sassi a publié\n"
        "Orange Tunisie débit faible à Zahrouni\n"
        "Plus pertinents\n"
        "Client\n"
        "Ok"
    )

    preview = _post_preview_from_page_text(page)

    assert preview is not None
    assert preview.author == "Lass Sassi"
    assert "Zahrouni" in (preview.body or "")


def test_group_href_is_not_a_usable_profile_unless_member_path():
    assert _is_facebook_group_non_member_href(
        "https://www.facebook.com/groups/191265956175341"
    )
    assert _is_facebook_group_non_member_href(
        "https://www.facebook.com/groups/191265956175341/posts/1457242932910964"
    )
    assert not _is_facebook_group_non_member_href(
        "https://www.facebook.com/groups/191265956175341/user/123456"
    )
    assert not _is_facebook_group_non_member_href(
        "https://www.facebook.com/groups/mauvais-plan-tunisie/user/123456"
    )
    assert _public_facebook_profile_url(
        "https://www.facebook.com/groups/191265956175341"
    ) is None
    assert _public_facebook_profile_url(
        "https://www.facebook.com/groups/191265956175341/user/123456"
    ) == "https://www.facebook.com/profile.php?id=123456"
    assert _public_facebook_profile_url(
        "https://www.facebook.com/groups/mauvais-plan-tunisie/user/987"
    ) == "https://www.facebook.com/profile.php?id=987"
    assert _public_facebook_profile_url(
        "https://www.facebook.com/people/Lass-Sassi/555666"
    ) == "https://www.facebook.com/profile.php?id=555666"


def test_best_profile_url_from_hrefs_prefers_member_link():
    from app.services.social_scrape import _best_profile_url_from_hrefs

    hrefs = [
        "https://www.facebook.com/groups/191265956175341",
        "https://www.facebook.com/groups/191265956175341/posts/1457242932910964",
        "https://www.facebook.com/groups/191265956175341/user/4242",
    ]
    # Sans auteur : ne pas deviner
    assert _best_profile_url_from_hrefs(hrefs) is None
    assert _best_profile_url_from_hrefs(hrefs, author="Lass Sassi") == (
        "https://www.facebook.com/profile.php?id=4242"
    )


def test_profile_url_from_facebook_html_json_and_group_member():
    from app.services.social_scrape import _profile_url_from_facebook_html

    html = (
        '{"actors":[{"__typename":"User","name":"Lass Sassi","id":"99887766"}]}'
        ' other noise '
    )
    assert _profile_url_from_facebook_html(html, "Lass Sassi") == (
        "https://www.facebook.com/profile.php?id=99887766"
    )

    # Un autre user id voisin ne doit PAS être pris pour Lass Sassi
    html_wrong = (
        'Lass Sassi wrote something '
        '{"__typename":"User","name":"Other Person","id":"11111111"} '
        '"userID":"22222222"'
    )
    assert _profile_url_from_facebook_html(html_wrong, "Lass Sassi") is None

    # Lien membre collé au nom OK
    html3 = 'auteur Lass Sassi /groups/191265956175341/user/445566 suite'
    assert _profile_url_from_facebook_html(html3, "Lass Sassi") == (
        "https://www.facebook.com/profile.php?id=445566"
    )

    # Un seul membre ailleurs sur la page sans lien au nom → refusé
    html2 = 'only one member /groups/191265956175341/user/112233 and no name match context'
    assert _profile_url_from_facebook_html(html2, "Someone Else") is None


def test_preview_from_article_row_prefers_js_author():
    raw = (
        "Mauvais Plan Tunisie\n"
        "Lass Sassi\n"
        "2h\n"
        "🚨 Orange Tunisie... c'est vraiment normal ?\n"
        "J'habite à Zahrouni."
    )
    preview = _preview_from_article_row("Lass Sassi", raw)

    assert preview.author == "Lass Sassi"
    assert preview.body is not None
    assert "Orange Tunisie" in preview.body


def test_watch_text_cleaning_removes_group_ui_noise():
    text = (
        "Orange Tunisie\n"
        "12 followers\n"
        "And 4 friends are members.\n"
        "Publication importante … See more\n"
        "Reply\n"
        "Comment as Aziz"
    )

    assert clean_facebook_watch_text(text) == "Orange Tunisie\nPublication importante"


def test_facebook_host_fallback_and_mobile_url_helpers():
    url = "https://www.facebook.com/orange.tn/posts/123"

    assert _facebook_url_host_alternatives(url) == [
        url,
        "https://facebook.com/orange.tn/posts/123",
        "https://m.facebook.com/orange.tn/posts/123",
    ]
    assert _to_mobile_facebook_url(url) == "https://m.facebook.com/orange.tn/posts/123"
