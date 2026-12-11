# Databricks notebook source
df = spark.read.format("csv").load("dbfs:/FileStore/raw/sales.csv")
df2 = spark.read.parquet("/mnt/lake/bronze/orders")
spark.conf.set("fs.azure.account.key.lake.dfs.core.usgovcloudapi.net", dbutils.secrets.get("lake", "key"))
raw = spark.read.load("abfss://raw@lake.dfs.core.usgovcloudapi.net/events")

# COMMAND ----------

spark.table("hive_metastore.sales.orders").write.mode("overwrite").saveAsTable("sales.orders_copy")
model = mlflow.pyfunc.load_model("models:/churn/Production")
rdd = sc.parallelize([1, 2, 3])
