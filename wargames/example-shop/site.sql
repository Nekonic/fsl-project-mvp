CREATE DATABASE shop;
USE shop;
CREATE USER shop@localhost IDENTIFIED BY 'shop';
GRANT SELECT ON shop.* TO shop@localhost;
CREATE TABLE items (id INT PRIMARY KEY, name VARCHAR(50), price INT);
INSERT INTO items VALUES (1,'keyboard',30000),(2,'mouse',15000),(3,'monitor',210000);
CREATE TABLE users (id INT PRIMARY KEY, username VARCHAR(50), password VARCHAR(100));
INSERT INTO users VALUES (1,'admin',SHA2(UUID(),256)),(2,'user1',SHA2(UUID(),256)),(3,'user2',SHA2(UUID(),256));
