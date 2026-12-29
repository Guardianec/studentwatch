use super::*;

#[test]
fn only_release_and_clean_https_origin_allow_remote_analysis() {
    let ok = Url::parse("https://school.example/").unwrap();
    assert!(release_analysis("ua.postup.desktop", &ok));
    assert!(!release_analysis("ua.postup.desktop.rc100", &ok));
    assert!(!release_analysis("ua.postup.desktop.rc101", &ok));
    for value in [
        "http://127.0.0.1:18514",
        "http://school.example",
        "https://school.example/path",
        "https://name@school.example",
        "https://school.example/?query",
        "https://school.example/#fragment",
    ] {
        assert!(!release_analysis(
            "ua.postup.desktop",
            &Url::parse(value).unwrap()
        ));
    }
}
