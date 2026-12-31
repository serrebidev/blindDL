# Python modules blindDL uses that nixpkgs does not have, at exact versions.
# aebndl, audiobooker and the video-site modules have no usable release on PyPI, so they
# come from their repositories. To move one, change its version and hash.
{ lib, python3, fetchurl, fetchFromGitHub }:

let
  p = python3.pkgs;
  # A module published as a ready-made, pure-Python wheel.
  wheel = pname: version: license: url: hash: dependencies: p.buildPythonPackage {
    inherit pname version dependencies;
    format = "wheel";
    src = fetchurl { inherit url hash; };
    dontCheckRuntimeDeps = true;
    doCheck = false;
    meta = { inherit license; };
  };
  # A module built from its repository.
  git = pname: version: license: repo: rev: hash: dependencies: p.buildPythonPackage {
    inherit pname version dependencies;
    pyproject = true;
    src = fetchFromGitHub {
      owner = lib.head (lib.splitString "/" repo);
      repo = lib.last (lib.splitString "/" repo);
      inherit rev hash;
    };
    # Some ask for an older uv_build than nixpkgs has.
    postPatch = "sed -i -E 's/\"uv_build[^\"]*\"/\"uv_build\"/' pyproject.toml";
    build-system = [ p.uv-build p.hatchling p.setuptools p.wheel ];
    dontCheckRuntimeDeps = true;
    doCheck = false;
    meta = { inherit license; };
  };
  l = lib.licenses;

  chompjs = p.buildPythonPackage {
    pname = "chompjs";
    version = "1.4.1";
    pyproject = true;
    src = fetchurl {
      url = "https://files.pythonhosted.org/packages/8a/f1/cbf1868cf274bfe2b35c43e160bba21b47ee2a85fd1ddd6247106b1e1859/chompjs-1.4.1.tar.gz";
      hash = "sha256-/BptfwP6Y4E1Ewaozvql4JRuhBwl+6kZxybzXxo/xhQ=";
    };
    build-system = [ p.setuptools ];
    doCheck = false;
    meta.license = l.mit;
  };
  linguatag = wheel "linguatag" "7.8.1a1" l.asl20
    "https://files.pythonhosted.org/packages/e1/6c/a5838d9e506294fdf16f9ca99af713d24b07f06601621b87632b6f910295/linguatag-7.8.1a1-py3-none-any.whl"
    "sha256-JU0wquDmwXSjgnSxfOKJJJmMSRzC9TxwIhTlmMR43aE="
    [ ];
  ovos-spec-tools = wheel "ovos-spec-tools" "1.20.1a2" l.asl20
    "https://files.pythonhosted.org/packages/18/b3/35f7d97d30347b29fbc9744456532cfae6d0277ecbb25a203e47d5d2723a/ovos_spec_tools-1.20.1a2-py3-none-any.whl"
    "sha256-FPfuOpvhO2WEo5o39w+IfDaeWES6pH81Kq8SptTO+FY="
    [ linguatag ];
  mediavocab = wheel "mediavocab" "4.3.0a1" l.asl20
    "https://files.pythonhosted.org/packages/75/8e/016fce47a8af383d64c4170fb089888eb57f5649fa95bb309305582b958a/mediavocab-4.3.0a1-py3-none-any.whl"
    "sha256-LBrPOZ4zx7rPbPb9ub/RhRmW/gDj2mTfl91vi6tuH6g="
    [ p.pydantic ovos-spec-tools ];
  site-map-parser = wheel "site-map-parser" "0.3.9" l.mit
    "https://files.pythonhosted.org/packages/1c/c0/efef8242d4cab1263aea30e4d0ac985278ae32ee62bb815c6e2c92b0edcf/site_map_parser-0.3.9-py3-none-any.whl"
    "sha256-jGu6DjYYmo5nh6tNQedpU4zE6U8eF54J7WweCvX8MAA="
    [ p.lxml p.requests p.python-dateutil ];
  aioslsk = wheel "aioslsk" "1.7.5" l.gpl3Plus
    "https://files.pythonhosted.org/packages/f7/64/3e52e276553efe0cd76d9da347c60e54752cbb2759aa02b29d2f58057f50/aioslsk-1.7.5-py3-none-any.whl"
    "sha256-JxP6C9A6tfPV8ii8HLkSfeu6D6YZfEC7UJKraNNI0Wk="
    [ p.aiofiles p.async-upnp-client p.multidict p.mutagen p.pydantic p.pydantic-settings ];
  # What the video-site modules share.
  site = [ eaf_base_api p.beautifulsoup4 p.curl-cffi p.json5 p.m3u8 p.selectolax chompjs ];
  eaf_base_api = git "eaf_base_api" "5.1.0" l.agpl3Only "EchterAlsFake/eaf_base_api"
    "16b8cd8555f9cd31c7eda11d07be81dca34130c1"
    "sha256-kS6PgUbhKj1/lirWqU2OXxsorWfDpQQtxgBaoQOq1WY="
    [ p.cachetools p.curl-cffi p.tenacity ];
  Sex_API = git "Sex_API" "2.0" l.lgpl3Only "EchterAlsFake/unofficial-api-for-sex.com"
    "d7cccfd4c77c7cc4457860a4179d263646b8f819"
    "sha256-M5Yx0iCC2QkfpUkYwTJtNZ2FC0kPiP2a1ED/Nnz3zQE="
    site;
  aebndl = git "aebndl" "0.10.2" l.mit "hyper440/aebn-vod-downloader"
    "6b9fa7e66da27e36b0de115d8685ee64a24009e3"
    "sha256-1RfZqTaxhxvLvJI/6njliAvXchEM85iSRb6i3bKys1Q="
    [ p.curl-cffi p.lxml p.rich ];
  audiobooker = git "audiobooker" "1.1.3a1" l.mit "LeMetadatarr/audiobooker"
    "7fa0e4a4710846c6fbb84aaeb5c14609a541cb76"
    "sha256-raxfnXJ4P0QheTR+RdsML75mgoELrwCiSW4zd1Mjbsw="
    [ p.requests p.beautifulsoup4 p.feedparser p.rapidfuzz p.click site-map-parser mediavocab ];
  porngo_api = git "porngo_api" "1.4.4" l.lgpl3Only "EchterAlsFake/unofficial-api-for-porngo"
    "8548cb4b4aad382f2d9634b012da0f23843b89d9"
    "sha256-RG/ncrkZXc/V+F2Dmmfsexdg/z06BLnIV/UUc8hHAqw="
    site;
  unofficial-api-for-beeg = git "unofficial-api-for-beeg" "1.9.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-beeg"
    "4596e7366e57c3b2ce2d39bb36e0a2cbe7717c34"
    "sha256-Jb22DkYW+fg/bnHg7MSZRVe4QRw2rQsupTr//1uMBSQ="
    site;
  unofficial-api-for-eporner = git "unofficial-api-for-eporner" "3.2.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-eporner"
    "a3eae3950bc75f26c3b017f4730aadc81d709f5e"
    "sha256-mQXoddtGYNWya9u8ymfQYHcxUYkggT+Yzwdv7wlHpKs="
    site;
  unofficial-api-for-hqporner = git "unofficial-api-for-hqporner" "2.5.2" l.agpl3Only "EchterAlsFake/unofficial-api-for-hqporner"
    "7f607ed943345177f68710dfa3d22f324ee1f5f5"
    "sha256-hUXnLw1xZixU0bOr4szKtKq02mkV4W5ANessgh6i1Nk="
    site;
  unofficial-api-for-missav = git "unofficial-api-for-missav" "2.6.2" l.agpl3Only "EchterAlsFake/unofficial-api-for-missav"
    "123ba3bae2feec7ab3e67e36e22276acb43acbf1"
    "sha256-qEP61G9RsCFeKYP1rukEuQmL5ORUKfOytBxlDg1XYFU="
    site;
  unofficial-api-for-pornhub = git "unofficial-api-for-pornhub" "6.1.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-pornhub"
    "8b3003566080f1829837c76eee33c8ebee4f8143"
    "sha256-kIEjDJnyqXXSP7nfAxsraXutg3ITL/VTb+KWpColizA="
    site;
  unofficial-api-for-porntrex = git "unofficial-api-for-porntrex" "2.2.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-porntrex"
    "110693c09ff6b960f31cecea8508421280f2e6e8"
    "sha256-HzuHQtooWR0uqUFa3dl+f1gLJI3OwfRieLbr9ccvyew="
    site;
  unofficial-api-for-redtube = git "unofficial-api-for-redtube" "2.2.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-redtube"
    "2a2fd1872f23f30dd4d27e90ec85634718d58d0d"
    "sha256-o1i0IuYZw3IcFWBdtf2T/OA5UB2ms6h3SNE6DDqCXAs="
    site;
  unofficial-api-for-spankbang = git "unofficial-api-for-spankbang" "3.1.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-spankbang"
    "8dd084e98c1cf0ed6b5b80d72021194b842768b6"
    "sha256-DgbH8IeHAeSDqEkPlvnq7fmV/J3P3+4YzLeB0EE330s="
    site;
  unofficial-api-for-thumbzilla = git "unofficial-api-for-thumbzilla" "2.1.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-thumbzilla"
    "6a53a5aa72e27b48f3cdba0fa6ce13b759ab9410"
    "sha256-xq+iGxNDnzHqREWZM6+N4YW+vPUrRcBSKUZGn2PimXE="
    site;
  unofficial-api-for-tube8 = git "unofficial-api-for-tube8" "2.2.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-tube8"
    "6f5e36afca52391e9e187bae1f8f193aa8fc9b96"
    "sha256-5XmeBnQc/cP797yNwcBq3ogqRjD3h3eQcdnQA/mOnro="
    site;
  unofficial-api-for-xfreehd = git "unofficial-api-for-xfreehd" "2.1.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-xfreehd"
    "a7ac45f5d5efa3bc19182731e47489f77a452b2a"
    "sha256-ui+bZk+CcC6qXJ4GF3sLQLaX9H0anDZswf7YLtrywaY="
    site;
  unofficial-api-for-xhamster = git "unofficial-api-for-xhamster" "3.1.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-xhamster"
    "52d370288ac295980b32a66d3031c0bf7f774fe0"
    "sha256-HAyKu3ltts2jT9Bz6ofsrIYeJ/38fbwgfg2c7AVvtuA="
    site;
  unofficial-api-for-xnxx = git "unofficial-api-for-xnxx" "3.2.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-xnxx"
    "9a935cf776e0f5dcf599a31f631905d6da85573b"
    "sha256-CScp1MjFgte3ydpNyw17GhTaKyZ9/MEJbmPJFqspvnw="
    site;
  unofficial-api-for-xvideos = git "unofficial-api-for-xvideos" "3.1.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-xvideos"
    "c2b56ebcd883ca2dfc8262e0505d069b4c23a705"
    "sha256-5b4AFI82E5lMtYx8aYKjqm6LR9MNuEl7iqFsJNjqYAw="
    site;
  unofficial-api-for-youporn = git "unofficial-api-for-youporn" "2.2.0" l.agpl3Only "EchterAlsFake/unofficial-api-for-youporn"
    "47fbb0295bcd6693085fc29cda5a96510946c4d0"
    "sha256-ALJNUE9p4iQnBsSupmB0d8EiheqynkeAFueA8CdpzqM="
    site;
in
[
  aioslsk
  eaf_base_api
  Sex_API
  aebndl
  audiobooker
  porngo_api
  unofficial-api-for-beeg
  unofficial-api-for-eporner
  unofficial-api-for-hqporner
  unofficial-api-for-missav
  unofficial-api-for-pornhub
  unofficial-api-for-porntrex
  unofficial-api-for-redtube
  unofficial-api-for-spankbang
  unofficial-api-for-thumbzilla
  unofficial-api-for-tube8
  unofficial-api-for-xfreehd
  unofficial-api-for-xhamster
  unofficial-api-for-xnxx
  unofficial-api-for-xvideos
  unofficial-api-for-youporn
]
