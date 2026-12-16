package main

import (
	"errors"
	"strings"
	"testing"
)

// What may be published is an origin others can reach, and a refusal never
// repeats the URL, which may hold a credential.
func TestOnlyAPublicOriginMayBePublished(t *testing.T) {
	for _, u := range []string{"https://node.example", "http://node.example:8935", "http://8.8.8.8:8935", "https://[2606:4700::1111]:443"} {
		if _, err := parse([]string{"publish-uri", node, u}); err != nil {
			t.Errorf("%s refused: %v", u, err)
		}
	}
	for _, u := range []string{
		"", "node.example:8935", "ftp://node.example", "http://", "http://:8935", "HTTP://node.example",
		"http://secret@node.example", "http://user:secret@node.example:8935", "http://@node.example",
		"http://node.example/", "http://node.example/secret", "http://node.example?secret", "http://node.example?",
		"http://node.example#secret", "http://node.example#", "http://node.example/%zzsecret",
		"http://node.example:", "http://node.example:0", "http://node.example:08935", "http://node.example:65536",
		"http://localhost:8935", "http://secret:8935", "http://127.0.0.1:8935", "http://127.1:8935", "http://2130706433:8935",
		"http://0.0.0.0:8935", "http://10.0.0.2:8935", "http://192.168.1.2:8935", "http://100.64.0.1:8935", "http://169.254.1.1",
		"http://[::1]:8935", "http://[fd00::1]:8935", "http://[::ffff:10.0.0.2]:8935", "http://[fe80::1%25eth0]:8935",
		"http://secret_name.example", "http://node.example secret", "http://nöde.example",
	} {
		for _, words := range [][]string{{"check-uri", u}, {"publish-uri", node, u}, {"replace-uri", node, u}} {
			if _, err := parse(words); err == nil {
				t.Errorf("%s accepted %q", words[0], u)
			} else if strings.Contains(err.Error(), "secret") {
				t.Errorf("%s repeats the URL: %v", words[0], err)
			}
		}
	}
}

// A publication is sent only when the Registry holds no address, or
// another one that replace-uri was asked to replace. The test chain counts
// the transaction and takes none, so a send ends in an error here.
func TestAnAddressIsPublishedOnceAndNeverReplacedUnasked(t *testing.T) {
	const url, old = "https://node.example:8935", "https://old.example"
	for _, c := range []struct {
		name, action, now string
		says              string
		refused           bool
		sent              int
	}{
		{"none yet", "publish-uri", "", "", false, 1},
		{"already there", "publish-uri", url, "done already: ", false, 0},
		{"another one", "publish-uri", old, "refused: ", true, 0},
		{"another one, replaced", "replace-uri", old, "", false, 1},
		{"already replaced", "replace-uri", url, "done already: ", false, 0},
	} {
		chain := &fakeChain{uri: &c.now}
		out, refused, err := printed(t, serve(t, chain), c.action, node, url)
		if !strings.HasPrefix(out, c.says) || refused != c.refused || chain.sent != c.sent || (err != nil) != (c.sent > 0) {
			t.Errorf("%s: printed %q, refused %v, error %v, %d sent; want %q, refused %v, %d sent",
				c.name, out, refused, err, chain.sent, c.says, c.refused, c.sent)
		}
	}
}

// A Registry from before the listing is told apart from a failure, and a
// key that is not the node's operator key is refused; neither is sent.
func TestAPublicationThatCannotBeMadeIsNotSent(t *testing.T) {
	const url = "https://node.example:8935"
	before := &fakeChain{}
	out, _, err := printed(t, serve(t, before), "publish-uri", node, url)
	if !errors.Is(err, errNoListing) || !strings.HasPrefix(out, "not published: ") || before.sent != 0 {
		t.Errorf("before the listing: printed %q, error %v, %d sent", out, err, before.sent)
	}
	none := ""
	chain := &fakeChain{uri: &none, refuse: map[string]string{selector("setServiceURI(address,string)"): "NOT_AUTHORIZED"}}
	out, refused, err := printed(t, serve(t, chain), "publish-uri", node, url)
	if err != nil || !refused || !strings.HasPrefix(out, "refused: NOT_AUTHORIZED at block 100 (") || chain.sent != 0 {
		t.Errorf("another key: printed %q, refused %v, error %v, %d sent", out, refused, err, chain.sent)
	}
}
