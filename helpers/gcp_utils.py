import os

from google.cloud import storage


DEFAULT_CREDENTIAL_PATH = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")


class GCSHelper:
    """Small helper for reading and writing files in Google Cloud Storage."""

    def __init__(self, credentials_path=DEFAULT_CREDENTIAL_PATH):
        resolved_path = os.path.expanduser(credentials_path) if credentials_path else None

        if resolved_path and os.path.exists(resolved_path):
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = resolved_path
        elif resolved_path:
            raise FileNotFoundError(f"GCP credentials not found at: {resolved_path}")

        self.client = storage.Client()

    def upload_local_file(self, bucket_name, source_file_name, destination_blob_name):
        bucket = self.client.bucket(bucket_name)
        blob = bucket.blob(destination_blob_name)
        blob.upload_from_filename(source_file_name)
        print(f"Successfully uploaded {source_file_name} to gs://{bucket_name}/{destination_blob_name}")

    def upload_dataframe(self, df, bucket_name, destination_blob_name):
        bucket = self.client.bucket(bucket_name)
        blob = bucket.blob(destination_blob_name)
        csv_data = df.to_csv(index=False, encoding="utf-8")
        blob.upload_from_string(csv_data, content_type="text/csv")
        print(f"Successfully uploaded DataFrame directly to gs://{bucket_name}/{destination_blob_name}")

    def download_file(self, bucket_name, source_blob_name, destination_file_name):
        bucket = self.client.bucket(bucket_name)
        blob = bucket.blob(source_blob_name)
        blob.download_to_filename(destination_file_name)
        print(f"Successfully downloaded gs://{bucket_name}/{source_blob_name} to {destination_file_name}")
