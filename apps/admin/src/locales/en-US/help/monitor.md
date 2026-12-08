# Monitoring

## What monitoring shows {#read}

The charts come in three groups. Resources: whether the GPUs are put to use and whether any runs hot. Business: whether instances can be started. Platform: whether the API and the background tasks are healthy.

The charts are for watching trends. Anything that needs handling at once appears in the alerts.

## Time range {#range}

You can look at the last hour, 6 hours, 24 hours and 7 days. The longer the range, the more time each point stands for, and short spikes are flattened.

For custom charts or longer comparisons you can connect Grafana, see [Monitoring & logs](settings.md#monitoring).

## A chart has no data {#nodata}

A chart showing "No data yet" or "Data temporarily unavailable" usually means the metrics service is not connected. "Alerts and monitoring" on the platform status page gives the specific cause.

When only some nodes of a type report data, a note under the chart says so, for example "Shared: 3 of 8 nodes report data".

## How hot is too hot for a GPU {#temp}

The platform raises an alert when a GPU stays above 85°C for 5 minutes.

Check the room temperature and the fans first, then whether a single instance has been at full load for a long time.
