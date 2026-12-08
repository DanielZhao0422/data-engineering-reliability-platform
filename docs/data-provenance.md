# Data provenance and third-party rights

## USGS source

U.S. Geological Survey, 2026, USGS Water Data for the Nation, OGC API v1 continuous values and monitoring locations, U.S. Geological Survey National Water Information System database, accessed December 3, 2026. The pilot used instantaneous discharge, parameter `00060`, in cubic feet per second. Source values marked provisional are subject to revision. [Water Data citation guidance](https://waterdata.usgs.gov/citation/) ? [Dataset DOI](https://doi.org/10.5066/F7P55KJN) ? [USGS collection categories](https://waterdata.usgs.gov/data-collection-categories/) ? [USGS provisional-data disclaimer](https://water.usgs.gov/data/disclaimer.html)

USGS identifies its own produced data and information as U.S. public domain and asks for attribution. Third-party material and data furnished under other terms can retain separate rights. The named projection uses factual identifiers from the USGS monitoring catalog and original calculations over the retained snapshot. The cooperation credits below acknowledge station operations as reported by USGS. They do not assign ownership of individual readings or imply endorsement. This release includes no source imagery, agency marks, bulk measurement exports, capture bodies, or private lineage records. The acquisition report contains a short, credited pilot excerpt of provisional USGS readings for two stations. [USGS copyrights and credits](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits) ? [USGS data licensing](https://www.usgs.gov/data-management/data-licensing) ? [Acquisition pilot](source-acquisition.md#accepted-two-series-pilot)

## Static quality projection

[The seven-file website](../portfolio/README.md) publishes [one JSON payload](../portfolio/site/evidence/quality.json). Its historical grid is the half-open UTC window from 2026-09-04 00:00 through 2026-12-03 00:00. The projector joins the [accepted station roster](source-acquisition.md#accepted-ten-series-roster) to the retained Phase 7 grid audit. It computes the longest missing interval for each affected station, breaking ties by earliest start. The six examples reflect absence from the retained responses at the time of acquisition. The cause and subsequent availability are unknown. [Engineering evaluation](engineering-evaluation.md#genuine-usgs-results) ? [Projector](../portfolio/checks/project_quality.py)

| JSON fields | Provenance and treatment |
| --- | --- |
| `schema`, `evidence` | Project-defined version and evidence label |
| `series[].stationId`, `series[].label` | Public USGS monitoring location number and edited display name |
| `series[].expected`, `numeric`, `intervals` | Project-derived counts of expected 15-minute slots, matched numeric slots and contiguous missing intervals |
| `series[].example.start`, `end`, `slots` | Project-derived UTC gap bounds, inclusive start and exclusive end, and count of absent slots. `example` is null for the four unaffected stations. |

The HTML fallback repeats the station identities, counts and selected gaps. Its observation lineage example is synthetic. The live experiment and the browser simulations are labeled in the case study and lab. [Lab fallback](../portfolio/site/demo/index.html)

## Monitoring station credits

| USGS monitoring location | Cooperators and USGS programs credited on the station page |
| --- | --- |
| [12010000 ? Naselle River near Naselle](https://waterdata.usgs.gov/monitoring-location/USGS-12010000/) | Washington State Department of Ecology, USGS Federal Priority Streamgages |
| [12027500 ? Chehalis River near Grand Mound](https://waterdata.usgs.gov/monitoring-location/USGS-12027500/) | Washington State Department of Ecology, USGS Federal Priority Streamgages |
| [12035000 ? Satsop River near Satsop](https://waterdata.usgs.gov/monitoring-location/USGS-12035000/) | Washington State Department of Ecology, USGS Federal Priority Streamgages |
| [12061500 ? Skokomish River near Potlatch](https://waterdata.usgs.gov/monitoring-location/USGS-12061500/) | Skokomish Indian Tribe, Tacoma Power, USGS Cooperative Matching Funds |
| [12101500 ? Puyallup River at Puyallup](https://waterdata.usgs.gov/monitoring-location/USGS-12101500/) | Pierce County Planning and Public Works, U.S. Army Corps of Engineers Seattle District |
| [12113000 ? Green River near Auburn](https://waterdata.usgs.gov/monitoring-location/USGS-12113000/) | King County Department of Natural Resources, U.S. Army Corps of Engineers Seattle District |
| [12119000 ? Cedar River at Renton](https://waterdata.usgs.gov/monitoring-location/USGS-12119000/) | Seattle City Light, U.S. Army Corps of Engineers Seattle District |
| [12167000 ? North Fork Stillaguamish River near Arlington](https://waterdata.usgs.gov/monitoring-location/USGS-12167000/) | Snohomish County Conservation and Natural Resources Department, Washington State Department of Ecology, USGS Federal Priority Streamgages |
| [12200500 ? Skagit River near Mount Vernon](https://waterdata.usgs.gov/monitoring-location/USGS-12200500/) | Seattle City Light, Skagit County Public Works, U.S. Army Corps of Engineers Seattle District |
| [12213100 ? Nooksack River at Ferndale](https://waterdata.usgs.gov/monitoring-location/USGS-12213100/) | Whatcom County Flood Control Zone District, USGS Cooperative Matching Funds |

## Software and other materials

The [MIT license](../LICENSE) applies to Daniel Zhao?s original software and associated project documentation. The project authored the derived summaries and synthetic fixtures. Where those summaries describe USGS data, retain the source and station credits. The MIT license grants rights only in original project material. USGS data and external references retain their respective terms.

Python, PostgreSQL, dbt Core, dbt-postgres, Apache Airflow, container images, development tools and GitHub Actions are third-party components referenced in manifests, image pins or workflows. They are obtained separately under their own licenses. The repository and Pages bundle distribute no vendored dependency packages, runtime images, external reference documents, fonts, logos, stock photos or third-party JavaScript. The website uses project-authored HTML, CSS and JavaScript with system fonts. [Python license](https://docs.python.org/3/license.html) ? [PostgreSQL license](https://www.postgresql.org/about/licence/) ? [dbt Core license](https://github.com/dbt-labs/dbt-core/blob/main/LICENSE.md) ? [Apache Airflow license](https://github.com/apache/airflow/blob/main/LICENSE)
