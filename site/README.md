# percolator.crust.trade

`index.html` is the whole site: one file, with no scripts, images or outside requests. It works under the live site's
`default-src 'none'; style-src 'unsafe-inline'` policy.

Do not edit it by hand. Change `build.py`, or the benchmark results and rules that it reads, then:

```sh
python3 site/build.py          # write index.html
python3 site/build.py --check  # fail if it is out of date
```

Merging does not publish it. To publish, replace the page that the live host serves with this `index.html`, and keep the
response headers. The page links to files on the `crust` branch, so merge first.
