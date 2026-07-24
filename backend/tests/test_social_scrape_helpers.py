import pytest

from app.services.social_scrape import (
    _allowed_facebook_url,
    _facebook_post_urls_from_html,
    _facebook_url_host_alternatives,
    _normalize_facebook_post_url,
    _post_preview_from_page_text,
    _public_facebook_post_url,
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
