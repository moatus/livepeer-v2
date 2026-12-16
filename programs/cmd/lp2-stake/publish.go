package main

import (
	"context"
	"errors"
	"fmt"
	"net/netip"
	"net/url"
	"regexp"
	"strconv"
	"strings"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/rpc"
	"github.com/livepeer/node/destination"

	"lp2core/programs/chain"
)

// errNoListing is a publication to a Registry that keeps no service URI:
// nothing was sent (exit 4).
var errNoListing = errors.New("the Registry keeps no service URI")

// dnsName is a full host name: two labels or more, the last one starting
// with a letter, so neither "localhost" nor another spelling of an IPv4
// address is one.
var dnsName = regexp.MustCompile(`^([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]([A-Za-z0-9-]*[A-Za-z0-9])?$`)

// publicURL says why raw may not be published on the chain, where everyone
// reads it for good, or nil when it may: it is http:// or https://, a public
// IP address (destination.Public, the node's own rule) or a full host name,
// and an optional port, and nothing else. The error never repeats raw, which
// may hold a credential. A name is not resolved here: lp2-sender resolves it
// when the node joins.
func publicURL(raw string) error {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" {
		return errors.New("the URL to publish is not http:// or https:// with a host")
	}
	if raw != u.Scheme+"://"+u.Host {
		return errors.New("the URL to publish must be only http:// or https://, a host and an optional port: no user or password, path (not even a final /), query or fragment")
	}
	if port := u.Port(); port != "" || strings.HasSuffix(u.Host, ":") {
		if n, err := strconv.ParseUint(port, 10, 16); err != nil || n == 0 || port[0] == '0' {
			return errors.New("the URL to publish has a port that is not a number from 1 to 65535")
		}
	}
	host := u.Hostname()
	if ip, err := netip.ParseAddr(host); err == nil {
		if ip.Zone() != "" || !destination.Public(ip) {
			return errors.New("the URL to publish names an IP address that is not public")
		}
	} else if len(host) > 253 || !dnsName.MatchString(host) {
		return errors.New("the URL to publish names neither a public IP address nor a full host name")
	}
	return nil
}

// publishes says whether node's service URI is still to be sent as uri. It
// is not when the Registry holds uri already, nor, unless replace is set,
// when it holds another, which is a refusal. A Registry with no
// getServiceURI reverts, and is errNoListing.
func publishes(ctx context.Context, s *chain.Session, registry, node common.Address, uri string, replace bool) (send, refused bool, err error) {
	out, err := s.Call(ctx, registry, "getServiceURI", node)
	if isRevert(err) {
		fmt.Printf("not published: the Registry at %s keeps no service URI (its getServiceURI does not answer); nothing sent\n", registry)
		return false, false, errNoListing
	}
	if err != nil {
		return false, false, err
	}
	switch now := out[0].(string); {
	case now == uri:
		fmt.Printf("done already: %s is published at %s\n", node, uri)
		return false, false, nil
	case now != "" && !replace:
		fmt.Printf("refused: %s is published at another address, %q; nothing sent (replace-uri replaces it)\n", node, now)
		return false, true, nil
	}
	return true, false, nil
}

// isRevert says whether a call failed because the contract reverted, rather
// than because the chain could not be asked.
func isRevert(err error) bool {
	var re rpc.Error
	return errors.As(err, &re) && strings.Contains(strings.ToLower(re.Error()), "revert")
}
