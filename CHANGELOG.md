# Changelog

## [0.1.2](https://github.com/ximilian/officina/compare/officina-v0.1.1...officina-v0.1.2) (2027-01-02)


### Features

* **faber, magister:** enhance gate handling to support abort for merge_conflict and verification ([4c2173e](https://github.com/ximilian/officina/commit/4c2173ebf6091b00bccf97b406370ef73d49b19f))
* **faber, magister:** enhance merge conflict handling to support resume action for paused steps ([08a6297](https://github.com/ximilian/officina/commit/08a6297174d3d1101e61773eb8e69349daea6a07))
* **faber:** add conflict resolution process and related commands ([895ec2c](https://github.com/ximilian/officina/commit/895ec2c7751753710eb14ceb8d947cde318cdcc2))
* **faber:** add replan action for handling failed setups and update documentation ([ee91b93](https://github.com/ximilian/officina/commit/ee91b93923bf8ee2926e5fda4dd87454d74d0a26))
* **faber:** enhance conflict resolution process and improve diff handling ([f8beca3](https://github.com/ximilian/officina/commit/f8beca3428fcf70cbd8bd4a5ed3a2d6269adeacc))
* **graph, state, operations:** enhance merge conflict handling with detailed hunks and conflict kinds ([d452c7e](https://github.com/ximilian/officina/commit/d452c7e247da201ad2b58680c845d74843815b8b))
* **kotlin_helper:** add retry logic for transient download errors and update documentation ([ba26ed4](https://github.com/ximilian/officina/commit/ba26ed4d40226fc2231d4207a455fbc1c9143bb1))
* **kotlin:** add handling for AGP license warnings and packaging tasks in test profile ([e11affb](https://github.com/ximilian/officina/commit/e11affb7a185d2baeb9e0592ba481d1e337b5a2b))
* **magister, pacta:** enhance CLI output with rich terminal views and improve documentation ([eecaa2c](https://github.com/ximilian/officina/commit/eecaa2c306530147889cff7fa93201563a614cdf))
* **magister:** add version command and log version info with commit details ([50369d5](https://github.com/ximilian/officina/commit/50369d5a2464fcf7a3c3fc2600a605b4b7279893))
* **magister:** enhance commands and instructions for handling replan scenarios ([ee91b93](https://github.com/ximilian/officina/commit/ee91b93923bf8ee2926e5fda4dd87454d74d0a26))

## [0.1.1](https://github.com/ximilian/officina/compare/officina-v0.1.0...officina-v0.1.1) (2026-12-30)


### Features

* **faber:** print progress lines in headless runs ([3aad66b](https://github.com/ximilian/officina/commit/3aad66b046e8e42ef18fdc2319fc2bc20e894e18))
* **faber:** write OpenTelemetry spans with the otel extra ([8ef98ef](https://github.com/ximilian/officina/commit/8ef98ef4b5bf8fac27a150823de1e794a7f0d1a2))
* **magister:** enhance deployment documentation and update docker-compose for Mattermost and Vikunja ([18fbe53](https://github.com/ximilian/officina/commit/18fbe530cdf93fe3aba9aa1a95624145615b4e52))
* **magister:** log faber runs and add logs and status commands ([fa84b2e](https://github.com/ximilian/officina/commit/fa84b2e6234be6476fa5975ba3919f8074332dfa))
* **magister:** relay and export telemetry over OTLP ([53278fe](https://github.com/ximilian/officina/commit/53278fe23ee86230ec5bc9ac19b588b0847a95d0))
* **tests:** enable parallel test execution with pytest-xdist ([cacf371](https://github.com/ximilian/officina/commit/cacf371d5d6b2c4cff163d26e6cefa68b241cb3f))


### Documentation

* **pacta:** update schema_version description in README ([95f8eb5](https://github.com/ximilian/officina/commit/95f8eb5d83525d7cf23bb952afd911796f8c0b4e))

## 0.1.0 (2026-12-29)


### Features

* **faber:** add agent prompts ([71808e3](https://github.com/ximilian/officina/commit/71808e3c2262c3dafdd9f757b4b13089682aac5b))
* **faber:** add agent runtime and tools ([4a979e4](https://github.com/ximilian/officina/commit/4a979e4cbd12363a21243db2fbbd858a13640e83))
* **faber:** add CLI ([c7d339a](https://github.com/ximilian/officina/commit/c7d339ab5b8024431290db96ebb70707dc053353))
* **faber:** add contracts and persistence ([495b992](https://github.com/ximilian/officina/commit/495b9921a94651165729f761e43630e4b9b9e080))
* **faber:** add doctor and harness ([58c1cc2](https://github.com/ximilian/officina/commit/58c1cc20d294ffa1f759ec0ef34adab2676bbb9e))
* **faber:** add driver base and Python driver ([69843df](https://github.com/ximilian/officina/commit/69843df01d9a6d1ca0ba05d7b8175d6780782a54))
* **faber:** add execution, worktree and merge ([a3736eb](https://github.com/ximilian/officina/commit/a3736ebba56d814493f642d4e7d0e234e834a237))
* **faber:** add Go driver ([4dfa24a](https://github.com/ximilian/officina/commit/4dfa24ac78141c2903ba3731ee57979e84bff0da))
* **faber:** add help topic loading and core topics ([c28055d](https://github.com/ximilian/officina/commit/c28055d52730719bb8b3675eaa8aa1954442cea7))
* **faber:** add Kotlin driver ([fbe4e46](https://github.com/ximilian/officina/commit/fbe4e46b78fa4189d827355a0eb448932c5e442d))
* **faber:** add model providers ([1773b53](https://github.com/ximilian/officina/commit/1773b53eaface9f7839b95a33ec45715d7b5bbf6))
* **faber:** add package metadata and configuration ([c39eefb](https://github.com/ximilian/officina/commit/c39eefb71474ed14683ce61cc64b38fa5328c9f5))
* **faber:** add provider errors, cost and sanitizing ([c170dc3](https://github.com/ximilian/officina/commit/c170dc39a9b183803f8e4b74ee19fda06d334c51))
* **faber:** add remaining help topics ([8256aef](https://github.com/ximilian/officina/commit/8256aef2934b98862dbde57047f0fb6f4895e43f))
* **faber:** add scheduler, roadmap and replan ([b402e15](https://github.com/ximilian/officina/commit/b402e1585432bf5452967eabd1e2b157ab74b818))
* **faber:** add task and master graphs ([25aa624](https://github.com/ximilian/officina/commit/25aa624af9568326d26b711e0177214f7c676d80))
* **faber:** add workshop scaffolding ([3227ecc](https://github.com/ximilian/officina/commit/3227ecccb8b7712a7719476d108e6496c72a09d0))
* **magister:** add adapter base and registry ([a8b2a6b](https://github.com/ximilian/officina/commit/a8b2a6b0334224fa1d72bdb47cf15feb41bedfaf))
* **magister:** add agent and daemon ([1140e9e](https://github.com/ximilian/officina/commit/1140e9e29b276dd1e12eec0d370543ce58af73df))
* **magister:** add CLI ([2f4fa1d](https://github.com/ximilian/officina/commit/2f4fa1db4c1110c07f16c0a0445d8eca1a78d0ab))
* **magister:** add configuration and store ([510442b](https://github.com/ximilian/officina/commit/510442bf8ce33a34c5fb8dc54c26df1a7aef43f6))
* **magister:** add deployment files ([0d00e6b](https://github.com/ximilian/officina/commit/0d00e6b1bdb25d8b7e278dbd3044e38ed067352d))
* **magister:** add Forgejo adapter ([0e63c32](https://github.com/ximilian/officina/commit/0e63c32bd5c68753611a5093dca2ed9605bed692))
* **magister:** add GitHub adapter ([bec77a8](https://github.com/ximilian/officina/commit/bec77a834c175f96e998fd50dd217e5b0c11d6a1))
* **magister:** add help topics ([abdf3e7](https://github.com/ximilian/officina/commit/abdf3e76dbb2c5d074e2330742bf8d77292523d3))
* **magister:** add Jira and Mattermost adapters ([bde19e6](https://github.com/ximilian/officina/commit/bde19e6bb3738b19b6ec5a8b5dd0438de448410d))
* **magister:** add operations and plan audit ([f101791](https://github.com/ximilian/officina/commit/f101791be01dac8c58fa11e8fbf806fae890d7e1))
* **magister:** add sandbox, git and workspace ([c7b90c0](https://github.com/ximilian/officina/commit/c7b90c0644fce2fd53d9585e855427ee93f82bfe))
* **magister:** add Vikunja adapter ([d8b3216](https://github.com/ximilian/officina/commit/d8b3216db9e8765a43261d54da0314b24089dc7e))
* **pacta:** add JSON schemas and fixtures ([dd7c5f5](https://github.com/ximilian/officina/commit/dd7c5f5cb7e79dcc425f968ac0eeb1586143e18b))
* **pacta:** add shared contract models ([026e280](https://github.com/ximilian/officina/commit/026e28084fe0e041ad18afd8b1e520fd2f146362))
* **release:** update package versions to 0.0.0 and configure release strategy ([6e209f4](https://github.com/ximilian/officina/commit/6e209f4120bd2242fdc06ba870e04a91388f6d48))
* **review-fix:** add review fixer ([eb42f64](https://github.com/ximilian/officina/commit/eb42f64cc763812c75f4f0fac458c6ea5897993d))


### Documentation

* add project documentation ([60e175b](https://github.com/ximilian/officina/commit/60e175b4d834afa3548e27eb66af35d90dbf7d9c))
* **faber:** add package documentation ([0f80e4a](https://github.com/ximilian/officina/commit/0f80e4a4a1d1c3d1a606ac7e23e4e987900ff1e8))
* **magister:** add package documentation ([1fc454b](https://github.com/ximilian/officina/commit/1fc454b8a74b006d496c85f7b50313e9656db74b))

## Changelog
