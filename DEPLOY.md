# Deploying to Google Cloud Run

Everything is done in Cloud Shell, in the browser. Nothing to install on your computer.

## First time

1. Upload `chord-site.zip` to Cloud Shell (menu ⋮ > Upload).
2. Run:

```
unzip -o chord-site.zip
cd chord-site
ls            # must show the file called Dockerfile
gcloud config set project <your-project-id>
```

3. Deploy:

```
gcloud run deploy chordazon --source . --region us-central1 --allow-unauthenticated \
  --memory 2Gi --cpu 2 --max-instances 1 --min-instances 0 --no-cpu-throttling \
  --concurrency 20 --timeout 300 --cpu-boost --set-env-vars NUM_CORES=2
```

What the settings mean:

| Setting                  | Meaning                                                      |
| ------------------------ | ------------------------------------------------------------ |
| `--region us-central1`   | server location (outbound traffic is free there)             |
| `--memory 2Gi --cpu 2`   | 2 GB of memory and 2 CPUs                                    |
| `--max-instances 1`      | never more than one machine (main cost guard)                |
| `--min-instances 0`      | the machine stops when nobody visits                         |
| `--no-cpu-throttling`    | the analysis keeps running after the HTTP response           |
| `--concurrency 20`       | up to 20 simultaneous requests per machine                   |
| `--timeout 300`          | a request may last up to 300 seconds                         |
| `--cpu-boost`            | extra CPU while the container starts                         |
| `--set-env-vars NUM_CORES=2` | tells the engine how many CPUs it has                    |

## Updating

Upload the new zip, then:

```
cd ~
rm -rf chord-site && unzip -o chord-site.zip && cd chord-site
ls
gcloud run deploy chordazon --source . --region us-central1
```

The short command keeps the settings of the previous deployment.

## Reading the timings

Cloud Run > chordazon > Logs. Search for `TIMING` (one line per analysis) and `WARM-UP`.

## Stopping everything

```
gcloud run services delete chordazon --region us-central1
```
