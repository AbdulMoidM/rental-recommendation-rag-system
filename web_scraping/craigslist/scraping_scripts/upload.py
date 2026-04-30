#!/usr/bin/env python3
import os
from google.cloud import storage  # <--- The required import

def upload_to_gcs(local_path, bucket_name, bucket_path, destination_name):    
    """
    local_path: Path to the file on your machine (e.g., OUT_CSV)
    bucket_name: Your bucket ID (e.g., 'big-data-lab-2-project-data-store')
    bucket_path: The folder inside the bucket (e.g., 'data')
    blob_name: The desired filename (e.g., 'all_rentals.csv')
    """
    if not os.path.exists(local_path) or os.path.getsize(local_path) == 0:
        print(f"Skipping: {local_path} is missing or empty.")
        return
    
    try:
        client = storage.Client()
        bucket = client.bucket(bucket_name)
        full_blob_path = f"{bucket_path}/{destination_name}"
        blob = bucket.blob(full_blob_path)
        
        print(f"Uploading {local_path} to gs://{bucket_name}/{full_blob_path}...")
        blob.upload_from_filename(local_path)
        print("Upload complete and file overwritten.")
    except Exception as e:
        print(f"GCS Upload Error: {e}")

if __name__ == "__main__":
    
    # save path
    SAVE_PATH = "../data/detailed_craigslist_rentals.csv"
    
    # bucket name
    BUCKET_NAME = "big-data-lab-2-project-data-store"
    BUCKET_FOLDER = "raw/craigslist"
    DESTINATION_NAME = "all_rentals.csv"
    
    upload_to_gcs(SAVE_PATH, BUCKET_NAME, BUCKET_FOLDER, DESTINATION_NAME)
    