<?php
$db = new mysqli("localhost", "shop", "shop", "shop");
$rows = $db->query("SELECT id, name, price FROM items ORDER BY " . ($_GET["sort"] ?? "id"));
echo "<h1>Shop</h1><a href='/?sort=price'>price</a> <a href='/?sort=name'>name</a><ul>";
foreach ($rows as $row) echo "<li>" . htmlspecialchars($row["name"]) . " " . $row["price"] . "</li>";
echo "</ul>";
